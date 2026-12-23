"""Read-only GitHub REST API connector using the Trees API and local security policy."""

from __future__ import annotations

import base64
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from app.config.settings import Settings
from app.ingestion.local_connector import (
    DiscoveredFile,
    IngestResult,
    _utc_now_iso,
    build_manifest,
    compute_fallback_commit_sha,
)
from app.ingestion.security import (
    detect_language,
    is_allowed_extension,
    is_binary_bytes,
    is_excluded_dir,
    is_excluded_filename,
    is_safe_relative_posix_path,
    sha256_bytes,
)

_GITHUB_API_BASE = "https://api.github.com"
_GITHUB_RAW_BASE = "https://raw.githubusercontent.com"
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_MAX_SUBTREE_FETCHES = 60
_MAX_SUBTREE_DEPTH = 12


class GitHubIngestionError(RuntimeError):
    """Raised when GitHub repository URL validation or API fetching fails."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def parse_github_url(url: str) -> tuple[str, str]:
    """Strictly validate ``https://github.com/<owner>/<repo>`` and return ``(owner, repo)``."""
    raw = url.strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise GitHubIngestionError(
            f"Only https://github.com URLs are allowed: {url}", status_code=400
        )
    if parsed.netloc.lower() != "github.com":
        raise GitHubIngestionError(f"URL host must be github.com: {url}", status_code=400)
    if parsed.query or parsed.fragment or parsed.params:
        raise GitHubIngestionError(
            f"GitHub URL must not contain query or fragment: {url}", status_code=400
        )

    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) != 2:
        raise GitHubIngestionError(
            f"Expected https://github.com/<owner>/<repo>, got: {url}", status_code=400
        )

    owner, repo = segments
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo:
        raise GitHubIngestionError(
            f"Invalid GitHub owner/repo in URL: {url}", status_code=400
        )
    if not _SEGMENT_RE.match(owner) or not _SEGMENT_RE.match(repo):
        raise GitHubIngestionError(
            f"Invalid characters in GitHub owner/repo: {url}", status_code=400
        )
    if owner in (".", "..") or repo in (".", ".."):
        raise GitHubIngestionError(
            f"Invalid GitHub owner/repo segment: {url}", status_code=400
        )

    return owner, repo


def _build_headers(settings: Settings) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": f"{settings.reposage_app_name}/{settings.reposage_app_version}",
    }
    if settings.has_github_token:
        # Token is strictly header-only and never logged or placed in errors.
        headers["Authorization"] = f"Bearer {settings.github_token.get_secret_value().strip()}"
    return headers


def _check_response(resp: httpx.Response, context: str) -> None:
    remaining = resp.headers.get("X-RateLimit-Remaining")
    reset_at = resp.headers.get("X-RateLimit-Reset")

    if resp.status_code == 429 or (resp.status_code == 403 and remaining == "0"):
        reset_note = f" (reset={reset_at})" if reset_at else ""
        raise GitHubIngestionError(
            f"GitHub API rate limit exceeded while {context}{reset_note}.",
            status_code=429,
        )
    if resp.status_code == 401:
        raise GitHubIngestionError(
            f"GitHub API authentication failed (401) while {context}.",
            status_code=401,
        )
    if resp.status_code == 403:
        raise GitHubIngestionError(
            f"GitHub API access forbidden (403) while {context}.",
            status_code=403,
        )
    if resp.status_code == 404:
        raise GitHubIngestionError(
            f"GitHub resource not found (404) while {context}.",
            status_code=404,
        )
    if resp.status_code >= 400:
        raise GitHubIngestionError(
            f"GitHub API error ({resp.status_code}) while {context}.",
            status_code=502,
        )


def _fetch_json(
    client: httpx.Client,
    url: str,
    headers: dict[str, str],
    context: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        resp = client.get(url, headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise GitHubIngestionError(
            f"Network error while {context}: {exc.__class__.__name__}",
            status_code=502,
        ) from exc
    _check_response(resp, context)
    try:
        data = resp.json()
    except ValueError as exc:
        raise GitHubIngestionError(
            f"Invalid JSON response while {context}.",
            status_code=502,
        ) from exc
    if not isinstance(data, dict):
        raise GitHubIngestionError(
            f"Unexpected JSON payload while {context}.",
            status_code=502,
        )
    return data


def _fetch_blob_bytes(
    client: httpx.Client,
    owner: str,
    repo: str,
    commit_sha: str,
    entry: dict[str, Any],
    headers: dict[str, str],
    use_raw: bool,
) -> tuple[bytes | None, str | None]:
    """Fetch raw file bytes via raw.githubusercontent.com (for public repos) or Git Blobs API."""
    rel_path = str(entry.get("path", ""))

    if use_raw:
        quoted_path = quote(rel_path, safe="/")
        raw_url = f"{_GITHUB_RAW_BASE}/{owner}/{repo}/{commit_sha}/{quoted_path}"
        raw_headers = {"User-Agent": headers.get("User-Agent", "RepoSage/0.1.0")}
        try:
            resp = client.get(raw_url, headers=raw_headers)
        except httpx.HTTPError as exc:
            raise GitHubIngestionError(
                f"Network error while fetching raw file {rel_path}: {exc.__class__.__name__}",
                status_code=502,
            ) from exc
        if resp.status_code == 200:
            return resp.content, None
        if resp.status_code == 429:
            raise GitHubIngestionError(
                f"GitHub rate limit exceeded while fetching raw file {rel_path}.",
                status_code=429,
            )
        if resp.status_code not in (403, 404):
            raise GitHubIngestionError(
                f"GitHub raw fetch error ({resp.status_code}) while fetching {rel_path}.",
                status_code=502,
            )
        # Fall back to Git Blobs API if raw endpoint returned 403/404.

    blob_sha = str(entry.get("sha") or "")
    blob_url = str(
        entry.get("url")
        or f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/blobs/{blob_sha}"
    )
    if not blob_sha and not entry.get("url"):
        return None, "missing_blob_sha"

    blob_data = _fetch_json(
        client,
        blob_url,
        headers,
        context=f"fetching blob for {rel_path}",
    )
    encoding = str(blob_data.get("encoding") or "")
    raw_content_str = str(blob_data.get("content") or "")
    if encoding == "base64":
        try:
            return base64.b64decode(raw_content_str.encode("ascii"), validate=False), None
        except ValueError:
            return None, "invalid_base64"
    return raw_content_str.encode("utf-8"), None


def _collect_tree_blobs(
    client: httpx.Client,
    owner: str,
    repo: str,
    root_tree_sha: str,
    headers: dict[str, str],
    settings: Settings,
) -> tuple[list[dict[str, Any]], bool]:
    """Fetch git tree entries via the recursive API, falling back to bounded subtree walks."""
    tree_url = f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{root_tree_sha}"
    payload = _fetch_json(
        client,
        tree_url,
        headers,
        context=f"fetching recursive tree {root_tree_sha[:12]}",
        params={"recursive": "1"},
    )
    entries = payload.get("tree", [])
    if not isinstance(entries, list):
        raise GitHubIngestionError("GitHub tree API returned invalid 'tree' field.")

    if not payload.get("truncated"):
        blobs = [e for e in entries if isinstance(e, dict) and e.get("type") == "blob"]
        return blobs, False

    # Bounded fallback traversal when recursive response is truncated.
    blobs: list[dict[str, Any]] = []
    seen_blob_paths: set[str] = set()
    visited_trees: set[str] = set()
    fetch_count = 0
    was_capped = False

    def _walk_subtree(tree_sha_or_url: str, prefix: str, depth: int) -> None:
        nonlocal fetch_count, was_capped
        if depth > _MAX_SUBTREE_DEPTH or fetch_count >= _MAX_SUBTREE_FETCHES:
            was_capped = True
            return
        if tree_sha_or_url in visited_trees:
            return
        visited_trees.add(tree_sha_or_url)
        fetch_count += 1

        if tree_sha_or_url.startswith("http://") or tree_sha_or_url.startswith("https://"):
            target_url = tree_sha_or_url
        else:
            target_url = f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/git/trees/{tree_sha_or_url}"

        sub_data = _fetch_json(
            client,
            target_url,
            headers,
            context=f"fetching subtree {prefix or '/'}",
        )
        sub_entries = sub_data.get("tree", [])
        if not isinstance(sub_entries, list):
            return

        for entry in sub_entries:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("path", "")).strip("/")
            if not name:
                continue
            full_path = f"{prefix}/{name}" if prefix else name
            entry_type = entry.get("type")
            if entry_type == "tree":
                if is_excluded_dir(name, settings.excluded_dirs):
                    continue
                subtree_ref = entry.get("url") or entry.get("sha")
                if isinstance(subtree_ref, str) and subtree_ref:
                    _walk_subtree(subtree_ref, full_path, depth + 1)
            elif entry_type == "blob" and full_path not in seen_blob_paths:
                seen_blob_paths.add(full_path)
                normalized = dict(entry)
                normalized["path"] = full_path
                blobs.append(normalized)

    _walk_subtree(root_tree_sha, "", 0)
    return blobs, was_capped


def ingest_github_repository(
    repository_id: str,
    repo_url: str,
    settings: Settings,
    ref: str | None = None,
    http_client: httpx.Client | None = None,
    prefer_raw_content: bool | None = None,
) -> IngestResult:
    """Ingest a GitHub repository read-only via the REST API with full security filtering."""
    owner, repo = parse_github_url(repo_url)
    canonical_url = f"https://github.com/{owner}/{repo}"
    headers = _build_headers(settings)

    owns_client = http_client is None
    client = http_client or httpx.Client(
        timeout=20.0,
        follow_redirects=True,
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=6),
    )
    try:
        repo_meta = _fetch_json(
            client,
            f"{_GITHUB_API_BASE}/repos/{owner}/{repo}",
            headers,
            context=f"fetching metadata for {owner}/{repo}",
        )
        raw_ref = (ref or "").strip()
        target_ref = raw_ref or str(repo_meta.get("default_branch") or "main").strip() or "main"

        commit_meta = _fetch_json(
            client,
            f"{_GITHUB_API_BASE}/repos/{owner}/{repo}/commits/{target_ref}",
            headers,
            context=f"resolving ref '{target_ref}' for {owner}/{repo}",
        )
        commit_sha = str(commit_meta.get("sha") or "").strip()
        if not commit_sha:
            raise GitHubIngestionError(
                f"Could not resolve commit SHA for ref '{target_ref}'.",
                status_code=502,
            )

        tree_sha = commit_sha
        commit_obj = commit_meta.get("commit")
        if isinstance(commit_obj, dict):
            tree_obj = commit_obj.get("tree")
            if isinstance(tree_obj, dict) and isinstance(tree_obj.get("sha"), str):
                tree_sha = tree_obj["sha"]

        blobs, tree_capped = _collect_tree_blobs(client, owner, repo, tree_sha, headers, settings)

        files: list[DiscoveredFile] = []
        skipped: list[dict[str, str]] = []
        if tree_capped:
            skipped.append({"path": "<tree>", "reason": "subtree_traversal_capped"})

        candidates: list[dict[str, Any]] = []
        estimated_total_bytes = 0
        for entry in sorted(blobs, key=lambda e: str(e.get("path", ""))):
            rel_path = str(entry.get("path", ""))
            if not is_safe_relative_posix_path(rel_path, settings.excluded_dirs):
                skipped.append({"path": rel_path, "reason": "unsafe_or_excluded_path"})
                continue

            path_obj = Path(rel_path)
            if is_excluded_filename(path_obj.name, settings.excluded_file_patterns):
                skipped.append({"path": rel_path, "reason": "excluded_filename"})
                continue

            if not is_allowed_extension(path_obj, settings.allowed_extensions):
                skipped.append({"path": rel_path, "reason": "disallowed_extension"})
                continue

            if len(candidates) >= settings.reposage_max_files:
                skipped.append({"path": rel_path, "reason": "max_files_exceeded"})
                continue

            reported_size = int(entry.get("size") or 0)
            if reported_size > settings.reposage_max_file_bytes:
                skipped.append({"path": rel_path, "reason": "file_too_large"})
                continue

            if estimated_total_bytes + reported_size > settings.reposage_max_total_bytes:
                skipped.append({"path": rel_path, "reason": "max_total_bytes_exceeded"})
                continue

            if not str(entry.get("sha") or "") and not entry.get("url"):
                skipped.append({"path": rel_path, "reason": "missing_blob_sha"})
                continue

            candidates.append(entry)
            estimated_total_bytes += reported_size

        use_raw = (
            prefer_raw_content
            if prefer_raw_content is not None
            else (http_client is None and not bool(repo_meta.get("private", False)))
        )

        def _fetch_one(item: dict[str, Any]) -> tuple[bytes | None, str | None]:
            return _fetch_blob_bytes(client, owner, repo, commit_sha, item, headers, use_raw)

        if owns_client and len(candidates) > 1:
            with ThreadPoolExecutor(max_workers=6) as pool:
                fetched_results = list(pool.map(_fetch_one, candidates))
        else:
            fetched_results = [_fetch_one(item) for item in candidates]

        total_bytes = 0
        for entry, (raw_bytes, skip_reason) in zip(candidates, fetched_results, strict=True):
            rel_path = str(entry.get("path", ""))
            if skip_reason is not None or raw_bytes is None:
                skipped.append({"path": rel_path, "reason": skip_reason or "fetch_failed"})
                continue

            if len(files) >= settings.reposage_max_files:
                skipped.append({"path": rel_path, "reason": "max_files_exceeded"})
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

            path_obj = Path(rel_path)
            content = raw_bytes.decode("utf-8", errors="replace")
            line_count = len(content.splitlines()) if content else 0
            total_bytes += actual_size
            files.append(
                DiscoveredFile(
                    path=rel_path,
                    language=detect_language(path_obj),
                    size_bytes=actual_size,
                    sha256=sha256_bytes(raw_bytes),
                    content=content,
                    line_count=line_count,
                )
            )
    finally:
        if owns_client:
            client.close()

    files.sort(key=lambda item: item.path)
    resolved_sha = commit_sha or compute_fallback_commit_sha(files)
    indexed_at = _utc_now_iso()
    manifest = build_manifest(
        repository_id=repository_id,
        source_type="github",
        root=canonical_url,
        commit_sha=resolved_sha,
        indexed_at=indexed_at,
        settings=settings,
        files=files,
        skipped=skipped,
    )
    return IngestResult(
        repository_id=repository_id,
        source_type="github",
        root=canonical_url,
        commit_sha=resolved_sha,
        indexed_at=indexed_at,
        files=files,
        skipped=skipped,
        manifest=manifest,
    )
