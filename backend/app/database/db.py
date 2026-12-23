"""SQLite persistence layer, FTS5 lexical index, and lightweight code graph."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.models.schemas import (
    CodeChunkOut,
    FileRecordOut,
    IndexingStatus,
    RelationshipOut,
    RepositoryOut,
    SnapshotOut,
    SymbolOut,
)

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS repositories (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('local', 'github')),
    path_or_url TEXT NOT NULL,
    default_branch TEXT,
    access_scope TEXT NOT NULL DEFAULT 'private_local',
    owner_id TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    indexed_at TEXT NOT NULL,
    parser_version TEXT NOT NULL,
    embedding_model TEXT NOT NULL,
    embedding_dim INTEGER NOT NULL,
    index_schema_version TEXT NOT NULL,
    status TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    symbol_count INTEGER NOT NULL DEFAULT 0,
    relationship_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    manifest_json TEXT,
    FOREIGN KEY(repository_id) REFERENCES repositories(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_snapshots_repo_indexed
    ON snapshots(repository_id, indexed_at DESC);

CREATE TABLE IF NOT EXISTS file_records (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    path TEXT NOT NULL,
    language TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    indexing_status TEXT NOT NULL,
    line_count INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL DEFAULT '',
    UNIQUE(snapshot_id, path),
    FOREIGN KEY(snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_files_snapshot_path
    ON file_records(snapshot_id, path);

CREATE TABLE IF NOT EXISTS symbols (
    symbol_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    name TEXT NOT NULL,
    qualified_name TEXT NOT NULL,
    symbol_type TEXT NOT NULL,
    language TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    signature TEXT NOT NULL DEFAULT '',
    docstring TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_symbols_snapshot_name
    ON symbols(snapshot_id, name);
CREATE INDEX IF NOT EXISTS idx_symbols_snapshot_file
    ON symbols(snapshot_id, file_path);

CREATE TABLE IF NOT EXISTS code_chunks (
    chunk_id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    repository_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    file_path TEXT NOT NULL,
    symbol_id TEXT,
    symbol_name TEXT NOT NULL,
    symbol_type TEXT NOT NULL,
    language TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    content TEXT NOT NULL,
    vector_id TEXT,
    FOREIGN KEY(snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_snapshot_file
    ON code_chunks(snapshot_id, file_path);
CREATE INDEX IF NOT EXISTS idx_chunks_repo_sha
    ON code_chunks(repository_id, commit_sha);
CREATE INDEX IF NOT EXISTS idx_chunks_snapshot_symbol
    ON code_chunks(snapshot_id, symbol_name);

CREATE VIRTUAL TABLE IF NOT EXISTS code_chunks_fts USING fts5(
    chunk_id UNINDEXED,
    snapshot_id UNINDEXED,
    repository_id UNINDEXED,
    commit_sha UNINDEXED,
    file_path,
    symbol_name,
    content,
    tokenize = 'unicode61 tokenchars _'
);

CREATE TABLE IF NOT EXISTS relationships (
    id TEXT PRIMARY KEY,
    snapshot_id TEXT NOT NULL,
    source_symbol TEXT NOT NULL,
    target_symbol TEXT NOT NULL,
    type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    line_number INTEGER NOT NULL,
    extraction_method TEXT NOT NULL DEFAULT 'tree_sitter_ast',
    confidence REAL NOT NULL DEFAULT 1.0,
    FOREIGN KEY(snapshot_id) REFERENCES snapshots(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_rel_snapshot_source
    ON relationships(snapshot_id, source_symbol);
CREATE INDEX IF NOT EXISTS idx_rel_snapshot_target
    ON relationships(snapshot_id, target_symbol);
CREATE INDEX IF NOT EXISTS idx_rel_snapshot_type
    ON relationships(snapshot_id, type);

CREATE TABLE IF NOT EXISTS investigations (
    trace_id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    question TEXT NOT NULL,
    query_type TEXT NOT NULL,
    status TEXT NOT NULL,
    answer TEXT NOT NULL,
    citations_json TEXT NOT NULL,
    limitations_json TEXT NOT NULL,
    trace_steps_json TEXT NOT NULL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    stop_reason TEXT NOT NULL DEFAULT '',
    model_provider TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    retrieval_mode TEXT NOT NULL DEFAULT 'hybrid_graph',
    token_usage_json TEXT NOT NULL DEFAULT '{}',
    latency_ms REAL NOT NULL DEFAULT 0.0,
    owner_id TEXT NOT NULL DEFAULT 'default',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    start_line INTEGER NOT NULL,
    end_line INTEGER NOT NULL,
    relevance_score REAL NOT NULL DEFAULT 0.0,
    validation_status TEXT NOT NULL DEFAULT 'retrieved',
    FOREIGN KEY(trace_id) REFERENCES investigations(trace_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evaluation_runs (
    run_id TEXT PRIMARY KEY,
    repository_id TEXT NOT NULL,
    commit_sha TEXT NOT NULL,
    dataset_name TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def sanitize_fts_query(query: str) -> str:
    """Convert arbitrary natural-language/code text into a safe FTS5 OR query."""
    raw_tokens = _FTS_TOKEN_RE.findall(query)
    if not raw_tokens:
        return ""
    stop = {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "what",
        "where",
        "when",
        "how",
        "why",
        "does",
        "into",
        "about",
        "are",
        "is",
        "in",
        "of",
        "to",
        "on",
        "it",
        "an",
        "a",
        "simple",
        "simply",
        "easy",
        "plain",
        "english",
        "please",
        "explain",
        "tell",
        "me",
        "can",
        "you",
        "repo",
        "repository",
        "project",
        "codebase",
        "app",
        "application",
        "basically",
        "briefly",
        "do",
        "work",
        "works",
    }
    filtered = [t for t in raw_tokens if len(t) > 1 and t.lower() not in stop]
    tokens = filtered if filtered else [t for t in raw_tokens if len(t) > 0]
    # Deduplicate preserving order and bound query size
    seen: set[str] = set()
    unique: list[str] = []
    for tok in tokens:
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            unique.append(tok)
        if len(unique) >= 16:
            break
    if not unique:
        return ""
    # Prefix match on longer tokens helps identifier recall safely
    parts = [f'"{tok}"*' if len(tok) >= 4 else f'"{tok}"' for tok in unique]
    return " OR ".join(parts)


class Database:
    """Thread-safe SQLite database wrapper for RepoSage metadata, FTS5, and graph edges."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.executescript(SCHEMA_SQL)
            self._migrate_schema()
            self._conn.commit()

    def _migrate_schema(self) -> None:
        """Apply additive migrations for existing SQLite databases."""
        repo_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(repositories)").fetchall()
        }
        if "owner_id" not in repo_cols:
            self._conn.execute(
                "ALTER TABLE repositories ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'default'"
            )

        inv_cols = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(investigations)").fetchall()
        }
        if "owner_id" not in inv_cols:
            self._conn.execute(
                "ALTER TABLE investigations ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'default'"
            )

        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_repositories_owner ON repositories(owner_id)"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_investigations_owner ON investigations(owner_id)"
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    # ------------------------------------------------------------------
    # Repositories
    # ------------------------------------------------------------------

    def create_repository(
        self,
        *,
        repo_id: str,
        name: str,
        source_type: str,
        path_or_url: str,
        default_branch: str | None = None,
        access_scope: str = "private_local",
        owner_id: str = "default",
    ) -> RepositoryOut:
        created_at = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO repositories (id, name, source_type, path_or_url, default_branch, access_scope, owner_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (repo_id, name, source_type, path_or_url, default_branch, access_scope, owner_id, created_at),
            )
            self._conn.commit()
        return RepositoryOut(
            id=repo_id,
            name=name,
            source_type=source_type,  # type: ignore[arg-type]
            path_or_url=path_or_url,
            default_branch=default_branch,
            access_scope=access_scope,
            created_at=created_at,
            latest_snapshot=None,
        )

    def get_repository(
        self, repo_id: str, *, owner_id: str | None = None
    ) -> RepositoryOut | None:
        with self._lock:
            if owner_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM repositories WHERE id = ? AND owner_id = ?",
                    (repo_id, owner_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM repositories WHERE id = ?", (repo_id,)
                ).fetchone()
        if row is None:
            return None
        latest = self.get_latest_snapshot(repo_id)
        return RepositoryOut(
            id=row["id"],
            name=row["name"],
            source_type=row["source_type"],
            path_or_url=row["path_or_url"],
            default_branch=row["default_branch"],
            access_scope=row["access_scope"],
            created_at=row["created_at"],
            latest_snapshot=latest,
        )

    def list_repositories(self, *, owner_id: str | None = None) -> list[RepositoryOut]:
        with self._lock:
            if owner_id is not None:
                rows = self._conn.execute(
                    "SELECT * FROM repositories WHERE owner_id = ? ORDER BY created_at DESC",
                    (owner_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM repositories ORDER BY created_at DESC"
                ).fetchall()
        result: list[RepositoryOut] = []
        for row in rows:
            latest = self.get_latest_snapshot(row["id"])
            result.append(
                RepositoryOut(
                    id=row["id"],
                    name=row["name"],
                    source_type=row["source_type"],
                    path_or_url=row["path_or_url"],
                    default_branch=row["default_branch"],
                    access_scope=row["access_scope"],
                    created_at=row["created_at"],
                    latest_snapshot=latest,
                )
            )
        return result

    # ------------------------------------------------------------------
    # Snapshots
    # ------------------------------------------------------------------

    def create_snapshot(
        self,
        *,
        snapshot_id: str,
        repository_id: str,
        commit_sha: str,
        parser_version: str,
        embedding_model: str,
        embedding_dim: int,
        index_schema_version: str,
        status: IndexingStatus = "queued",
    ) -> SnapshotOut:
        indexed_at = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO snapshots (
                    id, repository_id, commit_sha, indexed_at,
                    parser_version, embedding_model, embedding_dim,
                    index_schema_version, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    repository_id,
                    commit_sha,
                    indexed_at,
                    parser_version,
                    embedding_model,
                    embedding_dim,
                    index_schema_version,
                    status,
                ),
            )
            self._conn.commit()
        return self.get_snapshot(snapshot_id)  # type: ignore[return-value]

    def update_snapshot_commit_sha(self, snapshot_id: str, commit_sha: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE snapshots SET commit_sha = ? WHERE id = ?",
                (commit_sha, snapshot_id),
            )
            self._conn.commit()

    def update_snapshot_status(
        self,
        snapshot_id: str,
        status: IndexingStatus,
        *,
        file_count: int | None = None,
        chunk_count: int | None = None,
        symbol_count: int | None = None,
        relationship_count: int | None = None,
        skipped_count: int | None = None,
        error_message: str | None = None,
        manifest_json: str | None = None,
    ) -> None:
        fields: list[str] = ["status = ?"]
        params: list[Any] = [status]
        mapping = {
            "file_count": file_count,
            "chunk_count": chunk_count,
            "symbol_count": symbol_count,
            "relationship_count": relationship_count,
            "skipped_count": skipped_count,
            "error_message": error_message,
            "manifest_json": manifest_json,
        }
        for col, val in mapping.items():
            if val is not None:
                fields.append(f"{col} = ?")
                params.append(val)
        params.append(snapshot_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE snapshots SET {', '.join(fields)} WHERE id = ?",
                tuple(params),
            )
            self._conn.commit()

    def _row_to_snapshot(self, row: sqlite3.Row) -> SnapshotOut:
        return SnapshotOut(
            id=row["id"],
            repository_id=row["repository_id"],
            commit_sha=row["commit_sha"],
            indexed_at=row["indexed_at"],
            parser_version=row["parser_version"],
            embedding_model=row["embedding_model"],
            embedding_dim=row["embedding_dim"],
            index_schema_version=row["index_schema_version"],
            status=row["status"],
            file_count=row["file_count"],
            chunk_count=row["chunk_count"],
            symbol_count=row["symbol_count"],
            relationship_count=row["relationship_count"],
            skipped_count=row["skipped_count"],
            error_message=row["error_message"],
            manifest_json=row["manifest_json"],
        )

    def get_snapshot(self, snapshot_id: str) -> SnapshotOut | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM snapshots WHERE id = ?", (snapshot_id,)
            ).fetchone()
        return self._row_to_snapshot(row) if row else None

    def get_latest_snapshot(
        self, repository_id: str, *, only_completed: bool = False
    ) -> SnapshotOut | None:
        with self._lock:
            if only_completed:
                row = self._conn.execute(
                    """
                    SELECT * FROM snapshots
                    WHERE repository_id = ? AND status IN ('completed', 'partial')
                    ORDER BY indexed_at DESC LIMIT 1
                    """,
                    (repository_id,),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT * FROM snapshots
                    WHERE repository_id = ?
                    ORDER BY indexed_at DESC LIMIT 1
                    """,
                    (repository_id,),
                ).fetchone()
        return self._row_to_snapshot(row) if row else None

    def get_snapshot_by_sha(self, repository_id: str, commit_sha: str) -> SnapshotOut | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM snapshots
                WHERE repository_id = ? AND commit_sha = ?
                ORDER BY indexed_at DESC LIMIT 1
                """,
                (repository_id, commit_sha),
            ).fetchone()
        return self._row_to_snapshot(row) if row else None

    # ------------------------------------------------------------------
    # Files
    # ------------------------------------------------------------------

    def insert_file_records(self, records: list[dict[str, Any]]) -> None:
        if not records:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO file_records (
                    id, snapshot_id, path, language, size_bytes, sha256,
                    indexing_status, line_count, content
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        r["id"],
                        r["snapshot_id"],
                        r["path"],
                        r["language"],
                        r["size_bytes"],
                        r["sha256"],
                        r["indexing_status"],
                        r.get("line_count", 0),
                        r.get("content", ""),
                    )
                    for r in records
                ],
            )
            self._conn.commit()

    def list_files_for_snapshot(self, snapshot_id: str) -> list[FileRecordOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, snapshot_id, path, language, size_bytes, sha256, indexing_status, line_count
                FROM file_records
                WHERE snapshot_id = ?
                ORDER BY path ASC
                """,
                (snapshot_id,),
            ).fetchall()
        return [
            FileRecordOut(
                id=r["id"],
                snapshot_id=r["snapshot_id"],
                path=r["path"],
                language=r["language"],
                size_bytes=r["size_bytes"],
                sha256=r["sha256"],
                indexing_status=r["indexing_status"],
                line_count=r["line_count"],
            )
            for r in rows
        ]

    def get_file_by_id(
        self, file_id: str, *, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        with self._lock:
            if owner_id is not None:
                row = self._conn.execute(
                    """
                    SELECT f.*, s.repository_id, s.commit_sha
                    FROM file_records f
                    JOIN snapshots s ON s.id = f.snapshot_id
                    JOIN repositories r ON r.id = s.repository_id
                    WHERE f.id = ? AND r.owner_id = ?
                    """,
                    (file_id, owner_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT f.*, s.repository_id, s.commit_sha
                    FROM file_records f
                    JOIN snapshots s ON s.id = f.snapshot_id
                    WHERE f.id = ?
                    """,
                    (file_id,),
                ).fetchone()
        return dict(row) if row else None

    def get_file_by_path(self, snapshot_id: str, path: str) -> dict[str, Any] | None:
        norm = path.replace("\\", "/")
        while norm.startswith("./"):
            norm = norm[2:]
        with self._lock:
            row = self._conn.execute(
                """
                SELECT f.*, s.repository_id, s.commit_sha
                FROM file_records f
                JOIN snapshots s ON s.id = f.snapshot_id
                WHERE f.snapshot_id = ? AND f.path = ?
                """,
                (snapshot_id, norm),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # Symbols, Chunks & FTS5
    # ------------------------------------------------------------------

    def insert_symbols(self, symbols: list[SymbolOut]) -> None:
        if not symbols:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO symbols (
                    symbol_id, snapshot_id, file_path, name, qualified_name,
                    symbol_type, language, start_line, end_line, signature, docstring
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        s.symbol_id,
                        s.snapshot_id,
                        s.file_path,
                        s.name,
                        s.qualified_name,
                        s.symbol_type,
                        s.language,
                        s.start_line,
                        s.end_line,
                        s.signature,
                        s.docstring,
                    )
                    for s in symbols
                ],
            )
            self._conn.commit()

    def get_symbols_for_snapshot(
        self, snapshot_id: str, *, file_path: str | None = None, name: str | None = None
    ) -> list[SymbolOut]:
        sql = "SELECT * FROM symbols WHERE snapshot_id = ?"
        params: list[Any] = [snapshot_id]
        if file_path is not None:
            sql += " AND file_path = ?"
            params.append(file_path.replace("\\", "/"))
        if name is not None:
            sql += " AND (name = ? OR qualified_name = ? OR name LIKE ?)"
            params.extend([name, name, f"%{name}%"])
        sql += " ORDER BY file_path, start_line"
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [
            SymbolOut(
                symbol_id=r["symbol_id"],
                snapshot_id=r["snapshot_id"],
                file_path=r["file_path"],
                name=r["name"],
                qualified_name=r["qualified_name"],
                symbol_type=r["symbol_type"],
                language=r["language"],
                start_line=r["start_line"],
                end_line=r["end_line"],
                signature=r["signature"],
                docstring=r["docstring"],
            )
            for r in rows
        ]

    def insert_chunks_and_fts(self, chunks: list[CodeChunkOut]) -> None:
        if not chunks:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO code_chunks (
                    chunk_id, snapshot_id, repository_id, commit_sha, file_path,
                    symbol_id, symbol_name, symbol_type, language,
                    start_line, end_line, content_hash, content, vector_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.chunk_id,
                        c.snapshot_id,
                        c.repository_id,
                        c.commit_sha,
                        c.file_path,
                        c.symbol_id,
                        c.symbol_name,
                        c.symbol_type,
                        c.language,
                        c.start_line,
                        c.end_line,
                        c.content_hash,
                        c.content,
                        c.vector_id or c.chunk_id,
                    )
                    for c in chunks
                ],
            )
            chunk_ids = [(c.chunk_id,) for c in chunks]
            self._conn.executemany(
                "DELETE FROM code_chunks_fts WHERE chunk_id = ?", chunk_ids
            )
            self._conn.executemany(
                """
                INSERT INTO code_chunks_fts (
                    chunk_id, snapshot_id, repository_id, commit_sha,
                    file_path, symbol_name, content
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.chunk_id,
                        c.snapshot_id,
                        c.repository_id,
                        c.commit_sha,
                        c.file_path,
                        c.symbol_name,
                        c.content,
                    )
                    for c in chunks
                ],
            )
            self._conn.commit()

    def _row_to_chunk(self, row: sqlite3.Row) -> CodeChunkOut:
        return CodeChunkOut(
            chunk_id=row["chunk_id"],
            snapshot_id=row["snapshot_id"],
            repository_id=row["repository_id"],
            commit_sha=row["commit_sha"],
            file_path=row["file_path"],
            symbol_id=row["symbol_id"],
            symbol_name=row["symbol_name"],
            symbol_type=row["symbol_type"],
            language=row["language"],
            start_line=row["start_line"],
            end_line=row["end_line"],
            content_hash=row["content_hash"],
            content=row["content"],
            vector_id=row["vector_id"],
        )

    def get_chunks_for_snapshot(
        self, snapshot_id: str, *, file_path: str | None = None
    ) -> list[CodeChunkOut]:
        if file_path is not None:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM code_chunks WHERE snapshot_id = ? AND file_path = ? ORDER BY start_line",
                    (snapshot_id, file_path.replace("\\", "/")),
                ).fetchall()
        else:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM code_chunks WHERE snapshot_id = ? ORDER BY file_path, start_line",
                    (snapshot_id,),
                ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def get_chunks_by_ids(self, chunk_ids: list[str]) -> list[CodeChunkOut]:
        if not chunk_ids:
            return []
        placeholders = ",".join("?" for _ in chunk_ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM code_chunks WHERE chunk_id IN ({placeholders})",
                tuple(chunk_ids),
            ).fetchall()
        by_id = {r["chunk_id"]: self._row_to_chunk(r) for r in rows}
        return [by_id[cid] for cid in chunk_ids if cid in by_id]

    def get_chunks_by_symbol(
        self, snapshot_id: str, symbol_name: str, limit: int = 5
    ) -> list[CodeChunkOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM code_chunks
                WHERE snapshot_id = ? AND (symbol_name = ? OR symbol_name LIKE ?)
                ORDER BY CASE WHEN symbol_name = ? THEN 0 ELSE 1 END, start_line
                LIMIT ?
                """,
                (snapshot_id, symbol_name, f"%.{symbol_name}", symbol_name, limit),
            ).fetchall()
        return [self._row_to_chunk(r) for r in rows]

    def fts_search(
        self,
        *,
        repository_id: str,
        commit_sha: str,
        query: str,
        limit: int = 12,
    ) -> list[tuple[CodeChunkOut, float]]:
        fts_query = sanitize_fts_query(query)
        if not fts_query:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT c.*, bm25(code_chunks_fts, 2.0, 4.0, 1.0) AS rank_score
                FROM code_chunks_fts f
                JOIN code_chunks c ON c.chunk_id = f.chunk_id
                WHERE code_chunks_fts MATCH ?
                  AND f.repository_id = ?
                  AND f.commit_sha = ?
                ORDER BY rank_score ASC
                LIMIT ?
                """,
                (fts_query, repository_id, commit_sha, limit),
            ).fetchall()
        results: list[tuple[CodeChunkOut, float]] = []
        for row in rows:
            # BM25 in SQLite returns negative numbers (more negative = better match)
            score = max(0.0, -float(row["rank_score"]))
            results.append((self._row_to_chunk(row), score))
        return results

    # ------------------------------------------------------------------
    # Relationships / Lightweight Code Graph
    # ------------------------------------------------------------------

    def insert_relationships(self, relationships: list[RelationshipOut]) -> None:
        if not relationships:
            return
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO relationships (
                    id, snapshot_id, source_symbol, target_symbol, type,
                    file_path, line_number, extraction_method, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        rel.id or uuid.uuid4().hex[:20],
                        rel.snapshot_id,
                        rel.source_symbol,
                        rel.target_symbol,
                        rel.type,
                        rel.file_path,
                        rel.line_number,
                        rel.extraction_method,
                        rel.confidence,
                    )
                    for rel in relationships
                ],
            )
            self._conn.commit()

    def _row_to_relationship(self, row: sqlite3.Row) -> RelationshipOut:
        return RelationshipOut(
            id=row["id"],
            snapshot_id=row["snapshot_id"],
            source_symbol=row["source_symbol"],
            target_symbol=row["target_symbol"],
            type=row["type"],
            file_path=row["file_path"],
            line_number=row["line_number"],
            extraction_method=row["extraction_method"],
            confidence=row["confidence"],
        )

    def get_relationships_for_snapshot(
        self, snapshot_id: str, *, file_path: str | None = None
    ) -> list[RelationshipOut]:
        if file_path is not None:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM relationships WHERE snapshot_id = ? AND file_path = ?",
                    (snapshot_id, file_path.replace("\\", "/")),
                ).fetchall()
        else:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT * FROM relationships WHERE snapshot_id = ?",
                    (snapshot_id,),
                ).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    def find_references(self, snapshot_id: str, symbol: str, limit: int = 30) -> list[RelationshipOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM relationships
                WHERE snapshot_id = ?
                  AND (target_symbol = ? OR target_symbol LIKE ?)
                ORDER BY confidence DESC, file_path, line_number
                LIMIT ?
                """,
                (snapshot_id, symbol, f"%.{symbol}", limit),
            ).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    def list_imports(self, snapshot_id: str, file_path: str | None = None) -> list[RelationshipOut]:
        sql = "SELECT * FROM relationships WHERE snapshot_id = ? AND type = 'IMPORTS'"
        params: list[Any] = [snapshot_id]
        if file_path:
            sql += " AND file_path = ?"
            params.append(file_path.replace("\\", "/"))
        sql += " ORDER BY file_path, line_number"
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    def get_callers(self, snapshot_id: str, symbol: str, limit: int = 25) -> list[RelationshipOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM relationships
                WHERE snapshot_id = ? AND type = 'CALLS'
                  AND (target_symbol = ? OR target_symbol LIKE ?)
                ORDER BY confidence DESC, file_path, line_number
                LIMIT ?
                """,
                (snapshot_id, symbol, f"%.{symbol}", limit),
            ).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    def get_callees(self, snapshot_id: str, symbol: str, limit: int = 25) -> list[RelationshipOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM relationships
                WHERE snapshot_id = ? AND type = 'CALLS'
                  AND (source_symbol = ? OR source_symbol LIKE ?)
                ORDER BY confidence DESC, file_path, line_number
                LIMIT ?
                """,
                (snapshot_id, symbol, f"%.{symbol}", limit),
            ).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    def search_tests(self, snapshot_id: str, symbol_or_term: str, limit: int = 20) -> list[RelationshipOut]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM relationships
                WHERE snapshot_id = ? AND type = 'TESTS'
                  AND (target_symbol LIKE ? OR source_symbol LIKE ? OR file_path LIKE ?)
                ORDER BY confidence DESC, file_path, line_number
                LIMIT ?
                """,
                (snapshot_id, f"%{symbol_or_term}%", f"%{symbol_or_term}%", f"%{symbol_or_term}%", limit),
            ).fetchall()
        return [self._row_to_relationship(r) for r in rows]

    # ------------------------------------------------------------------
    # Investigations & Evaluations
    # ------------------------------------------------------------------

    def save_investigation(self, data: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO investigations (
                    trace_id, repository_id, commit_sha, question, query_type,
                    status, answer, citations_json, limitations_json, trace_steps_json,
                    retry_count, stop_reason, model_provider, model_id, retrieval_mode,
                    token_usage_json, latency_ms, owner_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["trace_id"],
                    data["repository_id"],
                    data["commit_sha"],
                    data["question"],
                    data["query_type"],
                    data["status"],
                    data["answer"],
                    json.dumps(data.get("citations", [])),
                    json.dumps(data.get("limitations", [])),
                    json.dumps(data.get("trace_steps", [])),
                    data.get("retry_count", 0),
                    data.get("stop_reason", ""),
                    data.get("model_provider", ""),
                    data.get("model_id", ""),
                    data.get("retrieval_mode", "hybrid_graph"),
                    json.dumps(data.get("token_usage", {})),
                    data.get("latency_ms", 0.0),
                    data.get("owner_id") or "default",
                    data.get("created_at") or utc_now_iso(),
                ),
            )
            evidence_rows = data.get("evidence", [])
            if evidence_rows:
                self._conn.executemany(
                    """
                    INSERT OR REPLACE INTO evidence (
                        id, trace_id, chunk_id, file_path, start_line, end_line,
                        relevance_score, validation_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            e.get("id") or uuid.uuid4().hex[:20],
                            data["trace_id"],
                            e["chunk_id"],
                            e["file_path"],
                            e["start_line"],
                            e["end_line"],
                            e.get("relevance_score", 0.0),
                            e.get("validation_status", "retrieved"),
                        )
                        for e in evidence_rows
                    ],
                )
            self._conn.commit()

    def get_investigation(
        self, trace_id: str, *, owner_id: str | None = None
    ) -> dict[str, Any] | None:
        with self._lock:
            if owner_id is not None:
                row = self._conn.execute(
                    "SELECT * FROM investigations WHERE trace_id = ? AND owner_id = ?",
                    (trace_id, owner_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM investigations WHERE trace_id = ?", (trace_id,)
                ).fetchone()
        if not row:
            return None
        return {
            "trace_id": row["trace_id"],
            "repository_id": row["repository_id"],
            "commit_sha": row["commit_sha"],
            "question": row["question"],
            "query_type": row["query_type"],
            "status": row["status"],
            "answer": row["answer"],
            "citations": json.loads(row["citations_json"]),
            "limitations": json.loads(row["limitations_json"]),
            "trace_steps": json.loads(row["trace_steps_json"]),
            "retry_count": row["retry_count"],
            "stop_reason": row["stop_reason"],
            "model_provider": row["model_provider"],
            "model_id": row["model_id"],
            "retrieval_mode": row["retrieval_mode"],
            "token_usage": json.loads(row["token_usage_json"]),
            "latency_ms": row["latency_ms"],
            "owner_id": row["owner_id"],
            "created_at": row["created_at"],
        }

    def save_evaluation_run(
        self, run_id: str, repository_id: str, commit_sha: str, dataset_name: str, result: dict[str, Any]
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO evaluation_runs (
                    run_id, repository_id, commit_sha, dataset_name, result_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, repository_id, commit_sha, dataset_name, json.dumps(result), utc_now_iso()),
            )
            self._conn.commit()
