"""Repository registration, indexing, structure tree, and citation file viewer endpoints."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.ingestion.github_connector import GitHubIngestionError, parse_github_url
from app.ingestion.security import build_repo_structure_tree
from app.models.schemas import (
    FileContentOut,
    IndexRequest,
    IndexStatusOut,
    RepositoryCreate,
    RepositoryOut,
    RepoStructureOut,
    SnapshotOut,
)

router = APIRouter(prefix="/api", tags=["repositories"])


def _row_to_file_content(row: dict[str, Any]) -> FileContentOut:
    content = str(row.get("content", ""))
    lines = content.splitlines()
    numbered = [{"line": idx, "text": text} for idx, text in enumerate(lines, start=1)]
    return FileContentOut(
        file_id=row["id"],
        repository_id=row["repository_id"],
        snapshot_id=row["snapshot_id"],
        commit_sha=row["commit_sha"],
        path=row["path"],
        language=row["language"],
        line_count=int(row.get("line_count") or len(lines)),
        content=content,
        numbered_lines=numbered,
    )


@router.get("/repositories", response_model=list[RepositoryOut])
def list_repositories(request: Request) -> list[RepositoryOut]:
    return request.app.state.db.list_repositories()


@router.post("/repositories", response_model=RepositoryOut, status_code=201)
def register_repository(payload: RepositoryCreate, request: Request) -> RepositoryOut:
    db = request.app.state.db
    raw_target = payload.path_or_url.strip()

    if payload.source_type == "local":
        resolved = Path(raw_target).expanduser().resolve()
        if not resolved.exists() or not resolved.is_dir():
            raise HTTPException(
                status_code=400,
                detail="Local repository path does not exist or is not a directory.",
            )
        name = (payload.name or resolved.name).strip() or "local-repo"
        path_or_url = str(resolved)
        access_scope = payload.access_scope or "private_local"
    else:
        try:
            owner, repo_name = parse_github_url(raw_target)
        except (ValueError, GitHubIngestionError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        name = (payload.name or f"{owner}/{repo_name}").strip()
        path_or_url = raw_target
        access_scope = (
            payload.access_scope
            if payload.access_scope in ("public_github", "scoped_github")
            else "public_github"
        )

    repo_id = f"repo_{uuid.uuid4().hex[:12]}"
    return db.create_repository(
        repo_id=repo_id,
        name=name,
        source_type=payload.source_type,
        path_or_url=path_or_url,
        default_branch=payload.default_branch,
        access_scope=access_scope,
    )


@router.post("/repositories/{repo_id}/index", response_model=SnapshotOut)
def index_repository(
    repo_id: str,
    request: Request,
    payload: IndexRequest | None = None,
) -> SnapshotOut:
    db = request.app.state.db
    if db.get_repository(repo_id) is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")
    req = payload or IndexRequest()
    try:
        return request.app.state.indexer.index_repository(
            repo_id,
            force_full=req.force_full,
            ref=req.ref,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/repositories/{repo_id}/status", response_model=IndexStatusOut)
def get_repository_status(repo_id: str, request: Request) -> IndexStatusOut:
    db = request.app.state.db
    if db.get_repository(repo_id) is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")
    latest = db.get_latest_snapshot(repo_id)
    if latest is None:
        return IndexStatusOut(repository_id=repo_id, status="not_indexed")

    files = db.list_files_for_snapshot(latest.id)
    languages: dict[str, int] = {}
    for f in files:
        languages[f.language] = languages.get(f.language, 0) + 1
    return IndexStatusOut(
        repository_id=repo_id,
        status=latest.status,
        latest_snapshot=latest,
        languages=languages,
    )


@router.get("/repositories/{repo_id}/structure", response_model=RepoStructureOut)
def get_repository_structure(
    repo_id: str,
    request: Request,
    commit_sha: str | None = Query(default=None),
) -> RepoStructureOut:
    db = request.app.state.db
    if db.get_repository(repo_id) is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")
    snapshot = (
        db.get_snapshot_by_sha(repo_id, commit_sha)
        if commit_sha
        else db.get_latest_snapshot(repo_id, only_completed=True)
    )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No indexed snapshot found for repository.")
    files = db.list_files_for_snapshot(snapshot.id)
    return build_repo_structure_tree(files, repo_id, snapshot.commit_sha)


@router.get("/files/{file_id}", response_model=FileContentOut)
def get_file_by_id(file_id: str, request: Request) -> FileContentOut:
    row = request.app.state.db.get_file_by_id(file_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"File '{file_id}' not found.")
    return _row_to_file_content(row)


def _validate_rel_path(path: str) -> str:
    raw = path.replace("\\", "/")
    if raw.startswith("/") or ":" in raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="Invalid or unsafe file path.")
    if any(part == ".." for part in raw.split("/")):
        raise HTTPException(status_code=400, detail="Invalid or unsafe file path.")
    while raw.startswith("./"):
        raw = raw[2:]
    if not raw:
        raise HTTPException(status_code=400, detail="Invalid or unsafe file path.")
    return raw


@router.get("/repositories/{repo_id}/file", response_model=FileContentOut)
def get_repository_file_by_path(
    repo_id: str,
    request: Request,
    path: str = Query(..., min_length=1, max_length=512),
    commit_sha: str | None = Query(default=None),
) -> FileContentOut:
    norm = _validate_rel_path(path)

    db = request.app.state.db
    if db.get_repository(repo_id) is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")

    snapshot = (
        db.get_snapshot_by_sha(repo_id, commit_sha)
        if commit_sha
        else db.get_latest_snapshot(repo_id, only_completed=True)
    )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No indexed snapshot found for repository.")

    row = db.get_file_by_path(snapshot.id, norm)
    if row is None or row.get("repository_id") != repo_id:
        raise HTTPException(status_code=404, detail=f"File '{norm}' not found in snapshot.")
    return _row_to_file_content(row)
