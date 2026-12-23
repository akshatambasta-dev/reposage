"""End-to-end repository indexing pipeline with incremental content-hash reuse."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import defaultdict
from collections.abc import Callable
from typing import Any

import httpx
from pydantic import SecretStr

from app.config.settings import Settings
from app.database.db import Database
from app.ingestion.github_connector import ingest_github_repository
from app.ingestion.local_connector import IngestResult, ingest_local_repository
from app.models.schemas import (
    CodeChunkOut,
    FileRecordOut,
    RelationshipOut,
    SnapshotOut,
    SymbolOut,
)
from app.parsing.chunker import chunk_file, make_chunk_id
from app.parsing.tree_sitter_parser import parse_source_file

VectorIndexWriter = Callable[[list[CodeChunkOut]], None] | None


def _stable_id(*parts: str) -> str:
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _sanitize_error_message(
    exc: Exception,
    settings: Settings,
    extra_secrets: tuple[str, ...] = (),
) -> str:
    msg = f"{exc.__class__.__name__}: {exc}"
    for secret in (
        settings.github_token.get_secret_value().strip(),
        settings.gemini_api_key.get_secret_value().strip(),
        settings.nvidia_api_key.get_secret_value().strip(),
        settings.reposage_qdrant_api_key.get_secret_value().strip(),
        *(s.strip() for s in extra_secrets),
    ):
        if secret and len(secret) >= 4:
            msg = msg.replace(secret, "[REDACTED]")
    return msg[:1000]


def _invoke_vector_writer(vector_writer: Any, chunks: list[CodeChunkOut]) -> None:
    if vector_writer is None or not chunks:
        return
    if callable(vector_writer):
        vector_writer(chunks)
    elif hasattr(vector_writer, "upsert_chunks"):
        vector_writer.upsert_chunks(chunks)
    else:
        raise TypeError("vector_writer must be callable or implement upsert_chunks(chunks)")


class RepositoryIndexer:
    """Coordinates discovery, incremental reuse, parsing, chunking, and persistence."""

    def __init__(
        self,
        db: Database,
        settings: Settings,
        embedding_model: str | None = None,
        embedding_dim: int | None = None,
        vector_writer: Any = None,
    ) -> None:
        self.db = db
        self.settings = settings
        self.embedding_model = embedding_model or settings.reposage_embedding_model
        self.embedding_dim = embedding_dim if embedding_dim is not None else settings.reposage_embedding_dim
        self.vector_writer = vector_writer

    def enqueue_index(
        self,
        repository_id: str,
        *,
        force_full: bool = False,
        ref: str | None = None,
    ) -> tuple[SnapshotOut, bool]:
        """Enqueue an indexing snapshot if none is currently queued or running."""
        del force_full, ref
        repo = self.db.get_repository(repository_id)
        if repo is None:
            raise ValueError(f"Repository not found: {repository_id}")

        latest = self.db.get_latest_snapshot(repository_id)
        if latest is not None and latest.status in ("queued", "running"):
            return latest, False

        snapshot_id = uuid.uuid4().hex[:20]
        snapshot = self.db.create_snapshot(
            snapshot_id=snapshot_id,
            repository_id=repository_id,
            commit_sha="pending",
            parser_version=self.settings.parser_version,
            embedding_model=self.embedding_model,
            embedding_dim=self.embedding_dim,
            index_schema_version=self.settings.index_schema_version,
            status="queued",
        )
        return snapshot, True

    def run_queued_index(
        self,
        snapshot_id: str,
        repository_id: str,
        *,
        force_full: bool = False,
        ref: str | None = None,
        github_token_override: str | None = None,
    ) -> SnapshotOut | None:
        """Execute a previously queued snapshot without letting exceptions escape."""
        clean_token = github_token_override.strip() if github_token_override else ""
        extra_secrets: tuple[str, ...] = (clean_token,) if clean_token else ()
        try:
            return self.index_repository(
                repository_id,
                force_full=force_full,
                ref=ref,
                existing_snapshot_id=snapshot_id,
                github_token_override=clean_token or None,
            )
        except Exception as exc:
            self.db.update_snapshot_status(
                snapshot_id,
                "failed",
                error_message=_sanitize_error_message(
                    exc, self.settings, extra_secrets=extra_secrets
                ),
            )
            return None

    def index_repository(
        self,
        repository_id: str,
        *,
        force_full: bool = False,
        ref: str | None = None,
        http_client: httpx.Client | None = None,
        existing_snapshot_id: str | None = None,
        github_token_override: str | None = None,
    ) -> SnapshotOut:
        """Index a registered repository into a new immutable snapshot."""
        repo = self.db.get_repository(repository_id)
        if repo is None:
            raise ValueError(f"Repository not found: {repository_id}")

        clean_token = github_token_override.strip() if github_token_override else ""
        active_settings = (
            self.settings.model_copy(update={"github_token": SecretStr(clean_token)})
            if clean_token
            else self.settings
        )
        extra_secrets: tuple[str, ...] = (clean_token,) if clean_token else ()

        prev_snapshot: SnapshotOut | None = None
        if not force_full:
            candidate = self.db.get_latest_snapshot(repository_id, only_completed=True)
            if (
                candidate is not None
                and candidate.parser_version == active_settings.parser_version
                and candidate.embedding_model == self.embedding_model
                and candidate.embedding_dim == self.embedding_dim
                and candidate.index_schema_version == active_settings.index_schema_version
            ):
                prev_snapshot = candidate

        snapshot_id: str | None = existing_snapshot_id
        try:
            if existing_snapshot_id is not None:
                self.db.update_snapshot_status(existing_snapshot_id, "running")

            ingest_result: IngestResult
            if repo.source_type == "local":
                ingest_result = ingest_local_repository(
                    repository_id, repo.path_or_url, active_settings
                )
            elif repo.source_type == "github":
                ingest_result = ingest_github_repository(
                    repository_id,
                    repo.path_or_url,
                    active_settings,
                    ref=ref or repo.default_branch,
                    http_client=http_client,
                )
            else:
                raise ValueError(f"Unsupported repository source_type: {repo.source_type}")

            if existing_snapshot_id is not None:
                snapshot_id = existing_snapshot_id
                self.db.update_snapshot_commit_sha(snapshot_id, ingest_result.commit_sha)
            else:
                snapshot_id = uuid.uuid4().hex[:20]
                self.db.create_snapshot(
                    snapshot_id=snapshot_id,
                    repository_id=repository_id,
                    commit_sha=ingest_result.commit_sha,
                    parser_version=active_settings.parser_version,
                    embedding_model=self.embedding_model,
                    embedding_dim=self.embedding_dim,
                    index_schema_version=active_settings.index_schema_version,
                    status="running",
                )

            prev_files_by_path: dict[str, FileRecordOut] = {}
            prev_symbols_by_file: dict[str, list[SymbolOut]] = defaultdict(list)
            prev_chunks_by_file: dict[str, list[CodeChunkOut]] = defaultdict(list)
            prev_rels_by_file: dict[str, list[RelationshipOut]] = defaultdict(list)

            if prev_snapshot is not None:
                for pf in self.db.list_files_for_snapshot(prev_snapshot.id):
                    prev_files_by_path[pf.path] = pf
                for ps in self.db.get_symbols_for_snapshot(prev_snapshot.id):
                    prev_symbols_by_file[ps.file_path].append(ps)
                for pc in self.db.get_chunks_for_snapshot(prev_snapshot.id):
                    prev_chunks_by_file[pc.file_path].append(pc)
                for pr in self.db.get_relationships_for_snapshot(prev_snapshot.id):
                    prev_rels_by_file[pr.file_path].append(pr)

            file_records: list[dict[str, Any]] = []
            all_symbols: list[SymbolOut] = []
            all_chunks: list[CodeChunkOut] = []
            all_relationships: list[RelationshipOut] = []

            reused_files = 0
            parsed_files = 0
            has_partial = False
            parse_warnings: list[str] = []
            current_paths: set[str] = set()

            for discovered in ingest_result.files:
                current_paths.add(discovered.path)
                file_id = _stable_id(snapshot_id, discovered.path)
                prev_file = prev_files_by_path.get(discovered.path)

                if prev_file is not None and prev_file.sha256 == discovered.sha256:
                    # Incremental reuse: re-stamp entities with the new snapshot_id and commit_sha.
                    symbol_id_map: dict[str, str] = {}
                    for old_sym in prev_symbols_by_file.get(discovered.path, []):
                        new_sym_id = _stable_id(
                            snapshot_id,
                            old_sym.file_path,
                            old_sym.qualified_name,
                            str(old_sym.start_line),
                        )
                        symbol_id_map[old_sym.symbol_id] = new_sym_id
                        all_symbols.append(
                            old_sym.model_copy(
                                update={"symbol_id": new_sym_id, "snapshot_id": snapshot_id}
                            )
                        )

                    for old_chunk in prev_chunks_by_file.get(discovered.path, []):
                        new_chunk_id = make_chunk_id(
                            snapshot_id,
                            old_chunk.file_path,
                            old_chunk.symbol_name,
                            old_chunk.start_line,
                            old_chunk.end_line,
                        )
                        remapped_sym_id = (
                            symbol_id_map.get(old_chunk.symbol_id, old_chunk.symbol_id)
                            if old_chunk.symbol_id
                            else None
                        )
                        all_chunks.append(
                            old_chunk.model_copy(
                                update={
                                    "chunk_id": new_chunk_id,
                                    "snapshot_id": snapshot_id,
                                    "commit_sha": ingest_result.commit_sha,
                                    "symbol_id": remapped_sym_id,
                                    "vector_id": new_chunk_id,
                                }
                            )
                        )

                    for old_rel in prev_rels_by_file.get(discovered.path, []):
                        new_rel_id = _stable_id(
                            snapshot_id,
                            old_rel.file_path,
                            old_rel.source_symbol,
                            old_rel.target_symbol,
                            old_rel.type,
                            str(old_rel.line_number),
                        )
                        all_relationships.append(
                            old_rel.model_copy(
                                update={"id": new_rel_id, "snapshot_id": snapshot_id}
                            )
                        )

                    indexing_status = prev_file.indexing_status
                    if indexing_status == "partial":
                        has_partial = True
                    reused_files += 1
                else:
                    parsed = parse_source_file(
                        snapshot_id=snapshot_id,
                        file_path=discovered.path,
                        language=discovered.language,
                        content=discovered.content,
                    )
                    if parsed.has_syntax_errors:
                        has_partial = True
                        indexing_status = "partial"
                        parse_warnings.extend(parsed.warnings)
                    else:
                        indexing_status = "indexed"

                    chunks = chunk_file(
                        snapshot_id=snapshot_id,
                        repository_id=repository_id,
                        commit_sha=ingest_result.commit_sha,
                        file_path=discovered.path,
                        language=discovered.language,
                        content=discovered.content,
                        symbols=parsed.symbols,
                        max_chunk_lines=active_settings.reposage_max_chunk_lines,
                    )
                    all_symbols.extend(parsed.symbols)
                    all_chunks.extend(chunks)
                    all_relationships.extend(parsed.relationships)
                    parsed_files += 1

                file_records.append(
                    {
                        "id": file_id,
                        "snapshot_id": snapshot_id,
                        "path": discovered.path,
                        "language": discovered.language,
                        "size_bytes": discovered.size_bytes,
                        "sha256": discovered.sha256,
                        "indexing_status": indexing_status,
                        "line_count": discovered.line_count,
                        "content": discovered.content,
                    }
                )

            deleted_files = (
                len(set(prev_files_by_path.keys()) - current_paths)
                if prev_snapshot is not None
                else 0
            )

            # Persist structured metadata, FTS5 chunks, and lightweight graph edges.
            self.db.insert_file_records(file_records)
            self.db.insert_symbols(all_symbols)
            self.db.insert_chunks_and_fts(all_chunks)
            self.db.insert_relationships(all_relationships)

            # Sync dense vector store if configured.
            _invoke_vector_writer(self.vector_writer, all_chunks)

            manifest = dict(ingest_result.manifest)
            manifest["incremental"] = {
                "force_full": force_full,
                "previous_snapshot_id": prev_snapshot.id if prev_snapshot else None,
                "reused_files": reused_files,
                "parsed_files": parsed_files,
                "deleted_files": deleted_files,
            }
            if parse_warnings:
                manifest["warnings"] = parse_warnings[:100]

            final_status = "partial" if has_partial else "completed"
            self.db.update_snapshot_status(
                snapshot_id,
                final_status,
                file_count=len(file_records),
                chunk_count=len(all_chunks),
                symbol_count=len(all_symbols),
                relationship_count=len(all_relationships),
                skipped_count=len(ingest_result.skipped),
                manifest_json=json.dumps(manifest),
            )
            snapshot = self.db.get_snapshot(snapshot_id)
            if snapshot is None:
                raise RuntimeError(f"Snapshot disappeared after indexing: {snapshot_id}")
            return snapshot
        except Exception as exc:
            if snapshot_id is not None:
                self.db.update_snapshot_status(
                    snapshot_id,
                    "failed",
                    error_message=_sanitize_error_message(
                        exc, active_settings, extra_secrets=extra_secrets
                    ),
                )
            raise


def index_repository(
    db: Database,
    settings: Settings,
    repository_id: str,
    *,
    force_full: bool = False,
    ref: str | None = None,
    embedding_model: str | None = None,
    embedding_dim: int | None = None,
    vector_writer: Any = None,
    http_client: httpx.Client | None = None,
) -> SnapshotOut:
    """Convenience wrapper around ``RepositoryIndexer.index_repository``."""
    indexer = RepositoryIndexer(
        db=db,
        settings=settings,
        embedding_model=embedding_model,
        embedding_dim=embedding_dim,
        vector_writer=vector_writer,
    )
    return indexer.index_repository(
        repository_id,
        force_full=force_full,
        ref=ref,
        http_client=http_client,
    )
