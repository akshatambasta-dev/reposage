"""Read-only local repository discovery, security filtering, and manifest builder."""

from __future__ import annotations

import os
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.config.settings import Settings
from app.ingestion.security import (
    detect_language,
    is_allowed_extension,
    is_binary_bytes,
    is_excluded_dir,
    is_excluded_filename,
    normalize_and_validate_path,
    sha256_bytes,
    sha256_text,
)


@dataclass(slots=True)
class DiscoveredFile:
    """Validated source file discovered during local or GitHub ingestion."""

    path: str
    language: str
    size_bytes: int
    sha256: str
    content: str
    line_count: int


@dataclass(slots=True)
class IngestResult:
    """Complete output of a read-only repository discovery pass."""

    repository_id: str
    source_type: str
    root: str
    commit_sha: str
    indexed_at: str
    files: list[DiscoveredFile] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def compute_fallback_commit_sha(files: list[DiscoveredFile]) -> str:
    """Compute a deterministic snapshot identifier when no Git commit SHA is available."""
    digest_input = "\n".join(
        f"{item.path}:{item.sha256}" for item in sorted(files, key=lambda f: f.path)
    )
    return f"sha-{sha256_text(digest_input)[:12]}"


def build_manifest(
    *,
    repository_id: str,
    source_type: str,
    root: str,
    commit_sha: str,
    indexed_at: str,
    settings: Settings,
    files: list[DiscoveredFile],
    skipped: list[dict[str, str]],
) -> dict[str, Any]:
    """Emit a deterministic JSON-serializable snapshot manifest."""
    lang_counts = Counter(item.language for item in files)
    total_bytes = sum(item.size_bytes for item in files)
    return {
        "schema_version": settings.index_schema_version,
        "parser_version": settings.parser_version,
        "repository_id": repository_id,
        "source_type": source_type,
        "root": root,
        "commit_sha": commit_sha,
        "indexed_at": indexed_at,
        "limits": {
            "max_file_bytes": settings.reposage_max_file_bytes,
            "max_files": settings.reposage_max_files,
            "max_total_bytes": settings.reposage_max_total_bytes,
        },
        "summary": {
            "file_count": len(files),
            "skipped_count": len(skipped),
            "total_bytes": total_bytes,
            "languages": dict(sorted(lang_counts.items())),
        },
        "files": [
            {
                "path": item.path,
                "language": item.language,
                "size_bytes": item.size_bytes,
                "line_count": item.line_count,
                "sha256": item.sha256,
            }
            for item in sorted(files, key=lambda f: f.path)
        ],
        "skipped": sorted(skipped, key=lambda s: (s.get("path", ""), s.get("reason", ""))),
    }


def get_git_commit_sha(root: Path) -> str | None:
    """Safely read HEAD commit SHA via git without shell execution.

    Never executes repository code or shell commands; returns None on any failure.
    """
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None
    if completed.returncode != 0:
        return None
    sha = completed.stdout.strip()
    return sha if sha else None


def ingest_local_repository(
    repository_id: str,
    root_path: str | Path,
    settings: Settings,
) -> IngestResult:
    """Safely walk and ingest a local directory using strict read-only policies."""
    root = Path(root_path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"Repository directory does not exist: {root_path}")

    files: list[DiscoveredFile] = []
    skipped: list[dict[str, str]] = []
    total_bytes = 0

    for current_dir, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            dir_candidate = current_path / dname
            rel_dir = _safe_rel_label(root, dir_candidate)
            if is_excluded_dir(dname, settings.excluded_dirs):
                skipped.append({"path": rel_dir, "reason": "excluded_dir"})
                continue
            if dir_candidate.is_symlink():
                skipped.append({"path": rel_dir, "reason": "symlink_dir_skipped"})
                continue
            try:
                normalize_and_validate_path(root, dir_candidate)
            except ValueError:
                skipped.append({"path": rel_dir, "reason": "path_escape"})
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            candidate = current_path / fname
            rel_label = _safe_rel_label(root, candidate)

            if candidate.is_symlink():
                try:
                    resolved = normalize_and_validate_path(root, candidate)
                except ValueError:
                    skipped.append({"path": rel_label, "reason": "symlink_escape"})
                    continue
                if not resolved.is_file():
                    skipped.append({"path": rel_label, "reason": "not_a_regular_file"})
                    continue
            else:
                try:
                    resolved = normalize_and_validate_path(root, candidate)
                except ValueError:
                    skipped.append({"path": rel_label, "reason": "path_escape"})
                    continue

            rel_path = resolved.relative_to(root).as_posix()
            if candidate.is_symlink():
                # Use the repository-relative link path for reporting/policy checks
                rel_path = rel_label

            if is_excluded_filename(fname, settings.excluded_file_patterns):
                skipped.append({"path": rel_path, "reason": "excluded_filename"})
                continue

            if not is_allowed_extension(candidate, settings.allowed_extensions):
                skipped.append({"path": rel_path, "reason": "disallowed_extension"})
                continue

            if len(files) >= settings.reposage_max_files:
                skipped.append({"path": rel_path, "reason": "max_files_exceeded"})
                continue

            try:
                stat_size = resolved.stat().st_size
            except OSError:
                skipped.append({"path": rel_path, "reason": "stat_failed"})
                continue

            if stat_size > settings.reposage_max_file_bytes:
                skipped.append({"path": rel_path, "reason": "file_too_large"})
                continue

            if total_bytes + stat_size > settings.reposage_max_total_bytes:
                skipped.append({"path": rel_path, "reason": "max_total_bytes_exceeded"})
                continue

            try:
                raw_bytes = resolved.read_bytes()
            except OSError:
                skipped.append({"path": rel_path, "reason": "read_failed"})
                continue

            actual_size = len(raw_bytes)
            if actual_size > settings.reposage_max_file_bytes:
                skipped.append({"path": rel_path, "reason": "file_too_large"})
                continue

            if total_bytes + actual_size > settings.reposage_max_total_bytes:
                skipped.append({"path": rel_path, "reason": "max_total_bytes_exceeded"})
                continue

            if is_binary_bytes(raw_bytes):
                skipped.append({"path": rel_path, "reason": "binary_file"})
                continue

            content = raw_bytes.decode("utf-8", errors="replace")
            line_count = len(content.splitlines()) if content else 0
            total_bytes += actual_size
            files.append(
                DiscoveredFile(
                    path=rel_path,
                    language=detect_language(candidate),
                    size_bytes=actual_size,
                    sha256=sha256_bytes(raw_bytes),
                    content=content,
                    line_count=line_count,
                )
            )

    files.sort(key=lambda item: item.path)
    commit_sha = get_git_commit_sha(root) or compute_fallback_commit_sha(files)
    indexed_at = _utc_now_iso()
    manifest = build_manifest(
        repository_id=repository_id,
        source_type="local",
        root=str(root),
        commit_sha=commit_sha,
        indexed_at=indexed_at,
        settings=settings,
        files=files,
        skipped=skipped,
    )
    return IngestResult(
        repository_id=repository_id,
        source_type="local",
        root=str(root),
        commit_sha=commit_sha,
        indexed_at=indexed_at,
        files=files,
        skipped=skipped,
        manifest=manifest,
    )


def _safe_rel_label(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.name
