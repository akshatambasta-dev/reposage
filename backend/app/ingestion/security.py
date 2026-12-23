"""Security, path validation, secret exclusion, and tree building helpers for ingestion."""

from __future__ import annotations

import fnmatch
import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

from app.models.schemas import FileRecordOut, RepoStructureOut, TreeNode

_LANGUAGE_BY_EXT: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".md": "markdown",
    ".rst": "text",
    ".txt": "text",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".sh": "shell",
}

_ENTRY_POINT_NAMES: frozenset[str] = frozenset(
    {
        "main.py",
        "__main__.py",
        "app.py",
        "server.py",
        "router.py",
        "routes.py",
        "cli.py",
        "index.ts",
        "index.tsx",
        "index.js",
        "index.jsx",
        "app.ts",
        "app.tsx",
        "server.ts",
    }
)


def normalize_and_validate_path(root: Path, candidate: Path) -> Path:
    """Resolve both paths and raise ValueError if candidate escapes repository root.

    Defends against ``..`` path traversal and symlinks pointing outside ``root``.
    """
    root_resolved = root.resolve(strict=False)
    if candidate.is_absolute():
        target_resolved = candidate.resolve(strict=False)
    else:
        target_resolved = (root_resolved / candidate).resolve(strict=False)

    try:
        target_resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError(f"Path escapes repository root: {candidate}") from exc

    return target_resolved


def is_safe_relative_posix_path(rel_path: str, excluded_dirs: tuple[str, ...]) -> bool:
    """Validate a remote (e.g., GitHub tree) relative POSIX path."""
    if not rel_path or rel_path.startswith("/") or "\\" in rel_path:
        return False
    if "\x00" in rel_path:
        return False
    parts = rel_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False
    for parent_dir in parts[:-1]:
        if is_excluded_dir(parent_dir, excluded_dirs):
            return False
    return True


def is_excluded_dir(name: str, excluded_dirs: tuple[str, ...]) -> bool:
    """Return True if a directory name matches the denylist (case-insensitive)."""
    lowered = name.lower()
    return any(lowered == d.lower() for d in excluded_dirs)


def is_excluded_filename(filename: str, patterns: tuple[str, ...]) -> bool:
    """Return True if a file's basename matches any excluded secret/generated glob pattern."""
    base = Path(filename).name.lower()
    if base in {".env.example", ".env.sample"}:
        return False
    return any(fnmatch.fnmatchcase(base, pattern.lower()) for pattern in patterns)


def is_allowed_extension(path: Path, allowed_extensions: tuple[str, ...]) -> bool:
    """Return True if the file suffix is in the configured allowlist."""
    suffix = path.suffix.lower()
    if not suffix:
        return False
    return suffix in {ext.lower() for ext in allowed_extensions}


def is_binary_bytes(data: bytes) -> bool:
    """Heuristic binary detector checking for null bytes in the first 8 KiB."""
    return b"\x00" in data[:8192]


def detect_language(path: Path) -> str:
    """Map file extension to canonical RepoSage language identifier."""
    return _LANGUAGE_BY_EXT.get(path.suffix.lower(), "unknown")


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest for raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    """Return lowercase hex SHA-256 digest for UTF-8 encoded text."""
    return sha256_bytes(text.encode("utf-8"))


def build_repo_structure_tree(
    files: list[FileRecordOut],
    repository_id: str,
    commit_sha: str,
) -> RepoStructureOut:
    """Build a nested dirs-first file tree, language counts, and entry-point list."""
    lang_counts: Counter[str] = Counter()
    entry_points: list[str] = []

    root_bucket: dict[str, Any] = {"_dirs": {}, "_files": []}

    for file_rec in sorted(files, key=lambda f: f.path.lower()):
        norm_path = file_rec.path.replace("\\", "/").lstrip("./")
        lang_counts[file_rec.language] += 1
        parts = [p for p in norm_path.split("/") if p]
        if not parts:
            continue

        if parts[-1].lower() in _ENTRY_POINT_NAMES:
            entry_points.append(norm_path)

        cursor = root_bucket
        for idx, segment in enumerate(parts[:-1]):
            dir_path = "/".join(parts[: idx + 1])
            dirs_map = cursor["_dirs"]
            if segment not in dirs_map:
                dirs_map[segment] = {"_path": dir_path, "_dirs": {}, "_files": []}
            cursor = dirs_map[segment]

        cursor["_files"].append(
            TreeNode(
                name=parts[-1],
                path=norm_path,
                node_type="file",
                file_id=file_rec.id,
                language=file_rec.language,
                size_bytes=file_rec.size_bytes,
                children=[],
            )
        )

    def _materialize(bucket: dict[str, Any]) -> list[TreeNode]:
        dir_nodes: list[TreeNode] = []
        for dir_name in sorted(bucket["_dirs"].keys(), key=str.lower):
            sub_bucket = bucket["_dirs"][dir_name]
            dir_nodes.append(
                TreeNode(
                    name=dir_name,
                    path=sub_bucket["_path"],
                    node_type="dir",
                    children=_materialize(sub_bucket),
                )
            )
        file_nodes = sorted(bucket["_files"], key=lambda n: n.name.lower())
        return [*dir_nodes, *file_nodes]

    return RepoStructureOut(
        repository_id=repository_id,
        commit_sha=commit_sha,
        total_files=len(files),
        languages=dict(sorted(lang_counts.items())),
        entry_points=sorted(entry_points),
        tree=_materialize(root_bucket),
    )
