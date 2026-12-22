"""Nine typed, bounded, read-only repository investigation tools scoped to one snapshot."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.database.db import Database
from app.ingestion.security import build_repo_structure_tree
from app.models.schemas import RelationshipOut, RetrievalMode, RetrievedChunk, SymbolOut
from app.retrieval.hybrid import HybridRetriever


class ToolCallLimitError(RuntimeError):
    """Raised internally when an investigation exceeds its bounded tool-call budget."""


@dataclass
class ToolTraceRecord:
    """Sanitized record of a single read-only tool invocation."""

    tool_name: str
    args_summary: str
    result_summary: str
    duration_ms: float
    cached_or_skipped: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


def _is_safe_rel_path(path: str) -> bool:
    norm = path.replace("\\", "/").strip()
    if not norm or norm.startswith("/") or norm.startswith("~"):
        return False
    if len(norm) >= 2 and norm[1] == ":":  # Windows drive prefix
        return False
    parts = norm.split("/")
    if any(p == ".." for p in parts):
        return False
    return True


class RepoSageToolkit:
    """Snapshot-scoped read-only toolkit with call-count caps and duplicate prevention."""

    def __init__(
        self,
        *,
        db: Database,
        retriever: HybridRetriever,
        repository_id: str,
        snapshot_id: str,
        commit_sha: str,
        max_tool_calls: int = 8,
    ) -> None:
        self.db = db
        self.retriever = retriever
        self.repository_id = repository_id
        self.snapshot_id = snapshot_id
        self.commit_sha = commit_sha
        self.max_tool_calls = max(1, max_tool_calls)
        self.calls_used = 0
        self._seen_keys: dict[str, Any] = {}
        self.traces: list[ToolTraceRecord] = []

    def _begin_call(self, tool_name: str, key_parts: tuple[Any, ...]) -> tuple[bool, Any, str]:
        call_key = f"{tool_name}:{key_parts}"
        if call_key in self._seen_keys:
            return True, self._seen_keys[call_key], call_key
        if self.calls_used >= self.max_tool_calls:
            raise ToolCallLimitError(
                f"Reached bounded tool call limit ({self.max_tool_calls})."
            )
        self.calls_used += 1
        return False, None, call_key

    def _record(
        self,
        tool_name: str,
        args_summary: str,
        result_summary: str,
        started: float,
        *,
        cached_or_skipped: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self.traces.append(
            ToolTraceRecord(
                tool_name=tool_name,
                args_summary=args_summary[:180],
                result_summary=result_summary[:240],
                duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                cached_or_skipped=cached_or_skipped,
                metadata=metadata or {},
            )
        )

    # ------------------------------------------------------------------
    # Tool 1: search_code
    # ------------------------------------------------------------------
    def search_code(
        self,
        query: str,
        mode: RetrievalMode = "hybrid_graph",
        top_k: int = 6,
    ) -> list[RetrievedChunk]:
        started = time.perf_counter()
        bounded_k = max(1, min(int(top_k), 20))
        norm_query = query.strip()[:500]
        cached, prev, key = self._begin_call("search_code", (norm_query.lower(), mode, bounded_k))
        if cached:
            self._record(
                "search_code",
                f"query={norm_query!r}, mode={mode}",
                f"duplicate call skipped ({len(prev)} chunks cached)",
                started,
                cached_or_skipped=True,
            )
            return prev

        results = self.retriever.retrieve(
            norm_query,
            repository_id=self.repository_id,
            commit_sha=self.commit_sha,
            snapshot_id=self.snapshot_id,
            mode=mode,
            top_k=bounded_k,
        )
        self._seen_keys[key] = results
        self._record(
            "search_code",
            f"query={norm_query!r}, mode={mode}, top_k={bounded_k}",
            f"returned {len(results)} chunks",
            started,
            metadata={"count": len(results), "mode": mode},
        )
        return results

    # ------------------------------------------------------------------
    # Tool 2: get_file
    # ------------------------------------------------------------------
    def get_file(
        self,
        file_path: str,
        start_line: int = 1,
        end_line: int = 200,
    ) -> dict[str, Any] | None:
        started = time.perf_counter()
        raw_path = file_path.replace("\\", "/").strip()
        if not _is_safe_rel_path(raw_path):
            self._record(
                "get_file",
                f"path={file_path!r}",
                "rejected unsafe path",
                started,
                cached_or_skipped=True,
            )
            return None
        norm_path = raw_path
        while norm_path.startswith("./"):
            norm_path = norm_path[2:]

        s_line = max(1, int(start_line))
        e_line = max(s_line, min(int(end_line), s_line + 250))
        cached, prev, key = self._begin_call("get_file", (norm_path, s_line, e_line))
        if cached:
            return prev

        row = self.db.get_file_by_path(self.snapshot_id, norm_path)
        if row is None or row.get("repository_id") != self.repository_id:
            self._seen_keys[key] = None
            self._record("get_file", f"path={norm_path!r}", "file not found", started)
            return None

        lines = str(row.get("content", "")).splitlines()
        bounded_end = min(len(lines), e_line)
        excerpt = "\n".join(lines[s_line - 1 : bounded_end])
        result = {
            "file_id": row["id"],
            "file_path": norm_path,
            "language": row["language"],
            "start_line": s_line,
            "end_line": bounded_end,
            "line_count": len(lines),
            "content": excerpt,
        }
        self._seen_keys[key] = result
        self._record(
            "get_file",
            f"path={norm_path!r}, lines={s_line}-{e_line}",
            f"read lines {s_line}-{bounded_end} of {len(lines)}",
            started,
        )
        return result

    # ------------------------------------------------------------------
    # Tool 3: get_symbol
    # ------------------------------------------------------------------
    def get_symbol(self, symbol_name: str) -> list[SymbolOut]:
        started = time.perf_counter()
        clean = symbol_name.strip()[:120]
        cached, prev, key = self._begin_call("get_symbol", (clean.lower(),))
        if cached:
            return prev

        symbols = self.db.get_symbols_for_snapshot(self.snapshot_id, name=clean)[:15]
        self._seen_keys[key] = symbols
        self._record(
            "get_symbol",
            f"symbol={clean!r}",
            f"found {len(symbols)} symbols",
            started,
        )
        return symbols

    # ------------------------------------------------------------------
    # Tool 4: find_references
    # ------------------------------------------------------------------
    def find_references(self, symbol_name: str) -> list[RelationshipOut]:
        started = time.perf_counter()
        clean = symbol_name.strip()[:120]
        cached, prev, key = self._begin_call("find_references", (clean.lower(),))
        if cached:
            return prev

        refs = self.db.find_references(self.snapshot_id, clean, limit=25)
        self._seen_keys[key] = refs
        self._record(
            "find_references",
            f"symbol={clean!r}",
            f"found {len(refs)} references",
            started,
        )
        return refs

    # ------------------------------------------------------------------
    # Tool 5: list_imports
    # ------------------------------------------------------------------
    def list_imports(self, file_path: str | None = None) -> list[RelationshipOut]:
        started = time.perf_counter()
        norm_path: str | None = None
        if file_path:
            raw_path = file_path.replace("\\", "/").strip()
            if not _is_safe_rel_path(raw_path):
                self._record(
                    "list_imports",
                    f"file_path={file_path!r}",
                    "rejected unsafe path",
                    started,
                    cached_or_skipped=True,
                )
                return []
            norm_path = raw_path
            while norm_path.startswith("./"):
                norm_path = norm_path[2:]

        cached, prev, key = self._begin_call("list_imports", (norm_path,))
        if cached:
            return prev

        imports = self.db.list_imports(self.snapshot_id, file_path=norm_path)[:40]
        self._seen_keys[key] = imports
        self._record(
            "list_imports",
            f"file_path={norm_path!r}",
            f"found {len(imports)} imports",
            started,
        )
        return imports

    # ------------------------------------------------------------------
    # Tool 6: get_callers
    # ------------------------------------------------------------------
    def get_callers(self, symbol_name: str) -> list[RelationshipOut]:
        started = time.perf_counter()
        clean = symbol_name.strip()[:120]
        cached, prev, key = self._begin_call("get_callers", (clean.lower(),))
        if cached:
            return prev

        callers = self.db.get_callers(self.snapshot_id, clean, limit=20)
        self._seen_keys[key] = callers
        self._record(
            "get_callers",
            f"symbol={clean!r}",
            f"found {len(callers)} callers",
            started,
        )
        return callers

    # ------------------------------------------------------------------
    # Tool 7: get_callees
    # ------------------------------------------------------------------
    def get_callees(self, symbol_name: str) -> list[RelationshipOut]:
        started = time.perf_counter()
        clean = symbol_name.strip()[:120]
        cached, prev, key = self._begin_call("get_callees", (clean.lower(),))
        if cached:
            return prev

        callees = self.db.get_callees(self.snapshot_id, clean, limit=20)
        self._seen_keys[key] = callees
        self._record(
            "get_callees",
            f"symbol={clean!r}",
            f"found {len(callees)} callees",
            started,
        )
        return callees

    # ------------------------------------------------------------------
    # Tool 8: search_tests
    # ------------------------------------------------------------------
    def search_tests(self, symbol_or_term: str) -> list[RelationshipOut]:
        started = time.perf_counter()
        clean = symbol_or_term.strip()[:120]
        cached, prev, key = self._begin_call("search_tests", (clean.lower(),))
        if cached:
            return prev

        tests = self.db.search_tests(self.snapshot_id, clean, limit=20)
        self._seen_keys[key] = tests
        self._record(
            "search_tests",
            f"term={clean!r}",
            f"found {len(tests)} test links",
            started,
        )
        return tests

    # ------------------------------------------------------------------
    # Tool 9: get_repo_structure
    # ------------------------------------------------------------------
    def get_repo_structure(self) -> dict[str, Any]:
        started = time.perf_counter()
        cached, prev, key = self._begin_call("get_repo_structure", ())
        if cached:
            return prev

        files = self.db.list_files_for_snapshot(self.snapshot_id)
        structure = build_repo_structure_tree(files, self.repository_id, self.commit_sha)
        result = {
            "total_files": structure.total_files,
            "languages": structure.languages,
            "entry_points": structure.entry_points,
            "file_paths": [f.path for f in files[:60]],
        }
        self._seen_keys[key] = result
        self._record(
            "get_repo_structure",
            "()",
            f"{structure.total_files} files across {len(structure.languages)} languages",
            started,
        )
        return result
