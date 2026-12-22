"""AST-aware semantic chunking with exact line-range preservation and bounded windows."""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.models.schemas import CodeChunkOut, SymbolOut

_COMMENT_PREFIX_BY_LANG: dict[str, str] = {
    "python": "#",
    "javascript": "//",
    "typescript": "//",
    "tsx": "//",
    "css": "/*",
    "sql": "--",
    "yaml": "#",
    "toml": "#",
    "markdown": "#",
    "text": "#",
    "json": "//",
    "html": "<!--",
}


def make_chunk_id(
    snapshot_id: str,
    file_path: str,
    symbol_name: str,
    start_line: int,
    end_line: int,
) -> str:
    """Return a deterministic 24-char SHA-256 identifier for a snapshot chunk."""
    raw = f"{snapshot_id}|{file_path}|{symbol_name}|{start_line}|{end_line}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _format_header(file_path: str, language: str, symbol_name: str, parent_class: str = "") -> str:
    prefix = _COMMENT_PREFIX_BY_LANG.get(language, "#")
    parts = [f"File: {file_path}"]
    if parent_class:
        parts.append(f"Class: {parent_class}")
    if symbol_name:
        parts.append(f"Symbol: {symbol_name}")
    body = " | ".join(parts)
    if prefix == "<!--":
        return f"<!-- {body} -->"
    if prefix == "/*":
        return f"/* {body} */"
    return f"{prefix} {body}"


def _window_slices(start_line: int, end_line: int, max_chunk_lines: int) -> list[tuple[int, int]]:
    """Split an inclusive 1-based line range into overlapping bounded windows."""
    if max_chunk_lines < 1:
        max_chunk_lines = 120
    span = end_line - start_line + 1
    if span <= max_chunk_lines:
        return [(start_line, end_line)]

    overlap = min(10, max(1, max_chunk_lines // 4))
    step = max(1, max_chunk_lines - overlap)
    windows: list[tuple[int, int]] = []
    cur = start_line
    while cur <= end_line:
        win_end = min(end_line, cur + max_chunk_lines - 1)
        windows.append((cur, win_end))
        if win_end >= end_line:
            break
        cur += step
    return windows


def _emit_windows(
    *,
    chunks: list[CodeChunkOut],
    snapshot_id: str,
    repository_id: str,
    commit_sha: str,
    file_path: str,
    language: str,
    lines: list[str],
    start_line: int,
    end_line: int,
    symbol_id: str | None,
    symbol_name: str,
    symbol_type: str,
    parent_class: str,
    max_chunk_lines: int,
) -> None:
    total = len(lines)
    safe_start = max(1, start_line)
    safe_end = min(total, end_line)
    if safe_start > safe_end:
        return

    header = _format_header(file_path, language, symbol_name, parent_class=parent_class)
    for win_start, win_end in _window_slices(safe_start, safe_end, max_chunk_lines):
        snippet = "\n".join(lines[win_start - 1 : win_end])
        if not snippet.strip():
            continue
        chunk_content = f"{header}\n{snippet}"
        chunk_id = make_chunk_id(snapshot_id, file_path, symbol_name, win_start, win_end)
        chunks.append(
            CodeChunkOut(
                chunk_id=chunk_id,
                snapshot_id=snapshot_id,
                repository_id=repository_id,
                commit_sha=commit_sha,
                file_path=file_path,
                symbol_id=symbol_id,
                symbol_name=symbol_name,
                symbol_type=symbol_type,
                language=language,
                start_line=win_start,
                end_line=win_end,
                content_hash=_sha256_text(chunk_content),
                content=chunk_content,
                vector_id=chunk_id,
            )
        )


def chunk_file(
    snapshot_id: str,
    repository_id: str,
    commit_sha: str,
    file_path: str,
    language: str,
    content: str,
    symbols: list[SymbolOut],
    max_chunk_lines: int = 120,
) -> list[CodeChunkOut]:
    """Chunk a file along symbol boundaries with exact 1-based line citations.

    Oversized symbols and symbol-less files are split into overlapping windows
    bounded by ``max_chunk_lines``. Empty files return ``[]``.
    """
    norm_path = file_path.replace("\\", "/")
    if not content.strip():
        return []

    lines = content.splitlines()
    total_lines = len(lines)
    chunks: list[CodeChunkOut] = []

    if not symbols:
        sym_type = "section" if language in ("markdown", "text") else "module"
        sym_name = Path(norm_path).name or norm_path
        _emit_windows(
            chunks=chunks,
            snapshot_id=snapshot_id,
            repository_id=repository_id,
            commit_sha=commit_sha,
            file_path=norm_path,
            language=language,
            lines=lines,
            start_line=1,
            end_line=total_lines,
            symbol_id=None,
            symbol_name=sym_name,
            symbol_type=sym_type,
            parent_class="",
            max_chunk_lines=max_chunk_lines,
        )
        return chunks

    sorted_symbols = sorted(symbols, key=lambda s: (s.start_line, -(s.end_line - s.start_line)))
    methods_by_class: dict[str, list[SymbolOut]] = {}
    for sym in sorted_symbols:
        if sym.symbol_type == "method" and "." in sym.qualified_name:
            parent_qname = sym.qualified_name.rsplit(".", 1)[0]
            methods_by_class.setdefault(parent_qname, []).append(sym)

    covered_lines: set[int] = set()

    for sym in sorted_symbols:
        s_start = max(1, sym.start_line)
        s_end = min(total_lines, sym.end_line)
        if s_start > s_end:
            continue

        # For nested functions inside an already-covered small function, skip duplication.
        if sym.symbol_type == "function" and all(ln in covered_lines for ln in range(s_start, s_end + 1)):
            continue

        if sym.symbol_type == "class":
            class_methods = methods_by_class.get(sym.qualified_name, [])
            span = s_end - s_start + 1
            if class_methods and span > max_chunk_lines:
                # Emit class header/preamble up to first method so methods stay crisp & distinct.
                first_method_line = min(m.start_line for m in class_methods)
                preamble_end = min(s_end, max(s_start, first_method_line - 1))
                _emit_windows(
                    chunks=chunks,
                    snapshot_id=snapshot_id,
                    repository_id=repository_id,
                    commit_sha=commit_sha,
                    file_path=norm_path,
                    language=language,
                    lines=lines,
                    start_line=s_start,
                    end_line=preamble_end,
                    symbol_id=sym.symbol_id,
                    symbol_name=sym.qualified_name,
                    symbol_type="class",
                    parent_class="",
                    max_chunk_lines=max_chunk_lines,
                )
                covered_lines.update(range(s_start, preamble_end + 1))
            elif class_methods:
                # Small class: emit class preamble + methods? Keep whole class chunk only if tiny,
                # or emit class header + each method with parent class context.
                # Emit class preamble if methods exist so citations pinpoint the exact method.
                first_method_line = min(m.start_line for m in class_methods)
                preamble_end = min(s_end, max(s_start, first_method_line - 1))
                if preamble_end >= s_start:
                    _emit_windows(
                        chunks=chunks,
                        snapshot_id=snapshot_id,
                        repository_id=repository_id,
                        commit_sha=commit_sha,
                        file_path=norm_path,
                        language=language,
                        lines=lines,
                        start_line=s_start,
                        end_line=preamble_end,
                        symbol_id=sym.symbol_id,
                        symbol_name=sym.qualified_name,
                        symbol_type="class",
                        parent_class="",
                        max_chunk_lines=max_chunk_lines,
                    )
                    covered_lines.update(range(s_start, preamble_end + 1))
            else:
                _emit_windows(
                    chunks=chunks,
                    snapshot_id=snapshot_id,
                    repository_id=repository_id,
                    commit_sha=commit_sha,
                    file_path=norm_path,
                    language=language,
                    lines=lines,
                    start_line=s_start,
                    end_line=s_end,
                    symbol_id=sym.symbol_id,
                    symbol_name=sym.qualified_name,
                    symbol_type="class",
                    parent_class="",
                    max_chunk_lines=max_chunk_lines,
                )
                covered_lines.update(range(s_start, s_end + 1))
            continue

        parent_class = ""
        if sym.symbol_type == "method" and "." in sym.qualified_name:
            parent_class = sym.qualified_name.rsplit(".", 1)[0]

        _emit_windows(
            chunks=chunks,
            snapshot_id=snapshot_id,
            repository_id=repository_id,
            commit_sha=commit_sha,
            file_path=norm_path,
            language=language,
            lines=lines,
            start_line=s_start,
            end_line=s_end,
            symbol_id=sym.symbol_id,
            symbol_name=sym.qualified_name,
            symbol_type=sym.symbol_type,
            parent_class=parent_class,
            max_chunk_lines=max_chunk_lines,
        )
        covered_lines.update(range(s_start, s_end + 1))

    # Capture meaningful uncovered module-level regions (imports, constants, route wiring).
    uncovered_ranges: list[tuple[int, int]] = []
    range_start: int | None = None
    for line_no in range(1, total_lines + 1):
        if line_no not in covered_lines:
            if range_start is None:
                range_start = line_no
        elif range_start is not None:
            uncovered_ranges.append((range_start, line_no - 1))
            range_start = None
    if range_start is not None:
        uncovered_ranges.append((range_start, total_lines))

    for u_start, u_end in uncovered_ranges:
        region_lines = [ln for ln in lines[u_start - 1 : u_end] if ln.strip()]
        if len(region_lines) < 2 and len(chunks) > 0:
            continue
        if not region_lines:
            continue
        _emit_windows(
            chunks=chunks,
            snapshot_id=snapshot_id,
            repository_id=repository_id,
            commit_sha=commit_sha,
            file_path=norm_path,
            language=language,
            lines=lines,
            start_line=u_start,
            end_line=u_end,
            symbol_id=None,
            symbol_name="<module>",
            symbol_type="module",
            parent_class="",
            max_chunk_lines=max_chunk_lines,
        )

    chunks.sort(key=lambda c: (c.start_line, c.end_line, c.symbol_name))
    return chunks
