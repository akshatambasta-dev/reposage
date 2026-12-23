"""Repository registration, indexing, structure tree, and citation file viewer endpoints."""

from __future__ import annotations

import os
import posixpath
import uuid
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, Response

from app.api.request_context import (
    client_ip_from_request,
    extract_byok_github_token,
    resolve_owner_id,
)
from app.ingestion.github_connector import GitHubIngestionError, parse_github_url
from app.ingestion.security import build_repo_structure_tree
from app.models.schemas import (
    FileContentOut,
    GraphEdgeOut,
    GraphNodeOut,
    GraphSymbolBrief,
    IndexRequest,
    IndexStatusOut,
    RepoGraphOut,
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
    owner_id = resolve_owner_id(request)
    return request.app.state.db.list_repositories(owner_id=owner_id)


@router.post("/repositories", response_model=RepositoryOut, status_code=201)
def register_repository(payload: RepositoryCreate, request: Request) -> RepositoryOut:
    db = request.app.state.db
    settings = request.app.state.settings
    owner_id = resolve_owner_id(request)
    raw_target = payload.path_or_url.strip()

    if payload.source_type == "local":
        if settings.reposage_public_mode:
            raise HTTPException(
                status_code=403,
                detail=(
                    "Local folder indexing is disabled on this public deployment. "
                    "Paste a public GitHub URL instead, or run RepoSage locally via Docker."
                ),
            )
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
        owner_id=owner_id,
    )


@router.post("/repositories/{repo_id}/index", response_model=SnapshotOut)
def index_repository(
    repo_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    response: Response,
    payload: IndexRequest | None = None,
) -> SnapshotOut:
    db = request.app.state.db
    settings = request.app.state.settings
    owner_id = resolve_owner_id(request)
    if db.get_repository(repo_id, owner_id=owner_id) is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")

    if settings.reposage_rate_limit_enabled:
        allowed, retry_after = request.app.state.rate_limiter.check(
            "index",
            client_ip_from_request(request),
            limit=settings.reposage_rate_limit_index_per_hour,
        )
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail=f"Indexing rate limit exceeded. Try again in {retry_after} seconds.",
                headers={"Retry-After": str(retry_after)},
            )

    gh_token = extract_byok_github_token(request)
    req = payload or IndexRequest()
    try:
        if req.background and not os.getenv("VERCEL"):
            snap, created = request.app.state.indexer.enqueue_index(
                repo_id,
                force_full=req.force_full,
                ref=req.ref,
            )
            if created:
                background_tasks.add_task(
                    request.app.state.indexer.run_queued_index,
                    snap.id,
                    repo_id,
                    force_full=req.force_full,
                    ref=req.ref,
                    github_token_override=gh_token,
                )
            response.status_code = 202
            return snap

        return request.app.state.indexer.index_repository(
            repo_id,
            force_full=req.force_full,
            ref=req.ref,
            github_token_override=gh_token,
        )
    except GitHubIngestionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/repositories/{repo_id}/status", response_model=IndexStatusOut)
def get_repository_status(repo_id: str, request: Request) -> IndexStatusOut:
    db = request.app.state.db
    owner_id = resolve_owner_id(request)
    if db.get_repository(repo_id, owner_id=owner_id) is None:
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
    owner_id = resolve_owner_id(request)
    if db.get_repository(repo_id, owner_id=owner_id) is None:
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


_GRAPH_ENTRY_NAMES: frozenset[str] = frozenset(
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


def _resolve_target_file(
    target_symbol: str,
    symbol_to_file: dict[str, str],
    module_to_file: dict[str, str],
    stem_to_files: dict[str, list[str]],
    src_file: str = "",
) -> str | None:
    if not target_symbol:
        return None
    clean = target_symbol.strip()

    # Relative JS/TS imports (./components/Hero, ../data/portfolioData)
    if src_file and (clean.startswith("./") or clean.startswith("../")):
        base_dir = str(PurePosixPath(src_file.replace("\\", "/")).parent)
        base_dir = "" if base_dir == "." else base_dir
        joined = posixpath.normpath(f"{base_dir}/{clean}" if base_dir else clean)
        if not joined.startswith("..") and not joined.startswith("/"):
            candidates = [joined.lower()]
            if "." in joined.split("/")[-1]:
                candidates.append(joined.rsplit(".", 1)[0].lower())
            candidates.append(f"{joined}/index".lower())
            for cand in candidates:
                if cand in module_to_file:
                    return module_to_file[cand]

    # Relative Python imports (.analyzer, ..utils.helpers)
    if src_file and clean.startswith(".") and not clean.startswith("./") and not clean.startswith("../"):
        dots = len(clean) - len(clean.lstrip("."))
        remainder = clean[dots:].replace(".", "/")
        parent_parts = [p for p in str(PurePosixPath(src_file.replace("\\", "/")).parent).split("/") if p and p != "."]
        up = max(0, dots - 1)
        if up <= len(parent_parts):
            anchor = parent_parts[: len(parent_parts) - up]
            rel_mod = "/".join([*anchor, *(p for p in remainder.split("/") if p)])
            if rel_mod:
                for cand in (rel_mod.lower(), rel_mod.replace("/", ".").lower()):
                    if cand in module_to_file:
                        return module_to_file[cand]
                # Handle `from .analyzer import build_db` where last segment is a symbol
                parts = rel_mod.split("/")
                if len(parts) > 1:
                    parent_mod = "/".join(parts[:-1]).lower()
                    if parent_mod in module_to_file:
                        return module_to_file[parent_mod]

    if clean in symbol_to_file:
        return symbol_to_file[clean]

    lower = clean.lower()
    if lower in module_to_file:
        return module_to_file[lower]

    dotted = lower.replace("::", ".").replace("/", ".")
    if dotted in module_to_file:
        return module_to_file[dotted]

    # Try trailing identifier (e.g. "app.router.route_request" -> "route_request")
    if "." in clean:
        parts = clean.split(".")
        tail = parts[-1]
        if tail in symbol_to_file:
            return symbol_to_file[tail]
        prefix = ".".join(parts[:-1]).lower()
        if prefix in module_to_file:
            return module_to_file[prefix]
        tail_low = tail.lower()
        if tail_low in stem_to_files and len(stem_to_files[tail_low]) == 1:
            return stem_to_files[tail_low][0]

    # Unambiguous file stem match (e.g. "router" -> "app/router.py")
    if lower in stem_to_files and len(stem_to_files[lower]) == 1:
        return stem_to_files[lower][0]
    return None


@router.get("/repositories/{repo_id}/graph", response_model=RepoGraphOut)
def get_repository_graph(
    repo_id: str,
    request: Request,
    commit_sha: str | None = Query(default=None),
) -> RepoGraphOut:
    db = request.app.state.db
    owner_id = resolve_owner_id(request)
    repo = db.get_repository(repo_id, owner_id=owner_id)
    if repo is None:
        raise HTTPException(status_code=404, detail=f"Repository '{repo_id}' not found.")

    snapshot = (
        db.get_snapshot_by_sha(repo_id, commit_sha)
        if commit_sha
        else db.get_latest_snapshot(repo_id, only_completed=True)
    )
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No indexed snapshot found for repository.")

    files = db.list_files_for_snapshot(snapshot.id)
    symbols = db.get_symbols_for_snapshot(snapshot.id)
    relationships = db.get_relationships_for_snapshot(snapshot.id)

    repo_node_id = f"repo:{repo_id}"
    nodes_by_id: dict[str, GraphNodeOut] = {
        repo_node_id: GraphNodeOut(
            id=repo_node_id,
            label=repo.name,
            kind="repo",
            path="",
        )
    }

    symbols_by_file: dict[str, list[GraphSymbolBrief]] = {}
    symbol_to_file: dict[str, str] = {}
    for sym in symbols:
        brief = GraphSymbolBrief(
            name=sym.name,
            qualified_name=sym.qualified_name,
            symbol_type=sym.symbol_type,
            start_line=sym.start_line,
            end_line=sym.end_line,
            signature=sym.signature,
        )
        symbols_by_file.setdefault(sym.file_path, []).append(brief)
        # Prefer first defining file for unambiguous names
        symbol_to_file.setdefault(sym.qualified_name, sym.file_path)
        symbol_to_file.setdefault(sym.name, sym.file_path)

    module_to_file: dict[str, str] = {}
    stem_to_files: dict[str, list[str]] = {}
    languages: dict[str, int] = {}
    edges_by_key: dict[tuple[str, str, str], GraphEdgeOut] = {}
    edge_seq = 0

    def add_edge(
        source: str,
        target: str,
        edge_type: str,
        *,
        source_symbol: str = "",
        target_symbol: str = "",
        line_number: int = 0,
        confidence: float = 1.0,
        extraction_method: str = "tree_sitter_ast",
    ) -> None:
        nonlocal edge_seq
        if source == target:
            return
        key = (source, target, edge_type)
        existing = edges_by_key.get(key)
        if existing is not None and existing.confidence >= confidence:
            return
        edge_seq += 1
        edges_by_key[key] = GraphEdgeOut(
            id=existing.id if existing else f"e_{edge_seq}",
            source=source,
            target=target,
            type=edge_type,  # type: ignore[arg-type]
            source_symbol=source_symbol,
            target_symbol=target_symbol,
            line_number=line_number,
            confidence=confidence,
            extraction_method=extraction_method,
        )

    for f in files:
        norm = f.path.replace("\\", "/")
        languages[f.language] = languages.get(f.language, 0) + 1
        no_ext = norm.rsplit(".", 1)[0] if "." in norm.split("/")[-1] else norm
        module_to_file[no_ext.lower()] = norm
        module_to_file[no_ext.replace("/", ".").lower()] = norm
        stem = no_ext.split("/")[-1].lower()
        if stem != "__init__":
            stem_to_files.setdefault(stem, []).append(norm)
        elif "/" in no_ext:
            pkg = no_ext.rsplit("/", 1)[0]
            module_to_file[pkg.lower()] = norm
            module_to_file[pkg.replace("/", ".").lower()] = norm

        # Ensure directory hierarchy nodes exist
        parts = norm.split("/")
        parent_id = repo_node_id
        for idx in range(len(parts) - 1):
            dir_path = "/".join(parts[: idx + 1])
            dir_node_id = f"dir:{dir_path}"
            if dir_node_id not in nodes_by_id:
                nodes_by_id[dir_node_id] = GraphNodeOut(
                    id=dir_node_id,
                    label=parts[idx],
                    kind="dir",
                    path=dir_path,
                    parent_id=parent_id,
                )
                add_edge(parent_id, dir_node_id, "CONTAINS", extraction_method="structure")
            parent_id = dir_node_id

        file_node_id = f"file:{norm}"
        file_syms = symbols_by_file.get(norm, [])
        base_name = parts[-1]
        nodes_by_id[file_node_id] = GraphNodeOut(
            id=file_node_id,
            label=base_name,
            kind="file",
            path=norm,
            file_id=f.id,
            parent_id=parent_id,
            language=f.language,
            line_count=f.line_count,
            size_bytes=f.size_bytes,
            is_entry_point=base_name.lower() in _GRAPH_ENTRY_NAMES,
            symbol_count=len(file_syms),
            symbols=file_syms[:15],
        )
        add_edge(parent_id, file_node_id, "CONTAINS", extraction_method="structure")

    # Resolve route nodes and cross-file relationship edges
    for rel in relationships:
        src_file = rel.file_path.replace("\\", "/")
        src_node_id = f"file:{src_file}"
        if src_node_id not in nodes_by_id:
            continue

        if rel.type == "ROUTE_HANDLES":
            route_label = rel.source_symbol.strip() or rel.target_symbol.strip()
            route_node_id = f"route:{route_label}"
            if route_node_id not in nodes_by_id:
                nodes_by_id[route_node_id] = GraphNodeOut(
                    id=route_node_id,
                    label=route_label,
                    kind="route",
                    path=src_file,
                    parent_id=src_node_id,
                    language="route",
                )
            add_edge(
                route_node_id,
                src_node_id,
                "ROUTE_HANDLES",
                source_symbol=rel.source_symbol,
                target_symbol=rel.target_symbol,
                line_number=rel.line_number,
                confidence=rel.confidence,
                extraction_method=rel.extraction_method,
            )
            continue

        if rel.type == "DEFINES":
            continue

        target_file = _resolve_target_file(
            rel.target_symbol,
            symbol_to_file,
            module_to_file,
            stem_to_files,
            src_file=src_file,
        )
        if target_file is None or target_file == src_file:
            continue
        tgt_node_id = f"file:{target_file}"
        if tgt_node_id not in nodes_by_id:
            continue
        add_edge(
            src_node_id,
            tgt_node_id,
            rel.type,
            source_symbol=rel.source_symbol,
            target_symbol=rel.target_symbol,
            line_number=rel.line_number,
            confidence=rel.confidence,
            extraction_method=rel.extraction_method,
        )

    edges = list(edges_by_key.values())
    for edge in edges:
        if edge.source in nodes_by_id:
            nodes_by_id[edge.source].out_degree += 1
        if edge.target in nodes_by_id:
            nodes_by_id[edge.target].in_degree += 1

    nodes = list(nodes_by_id.values())
    return RepoGraphOut(
        repository_id=repo_id,
        repository_name=repo.name,
        commit_sha=snapshot.commit_sha,
        total_nodes=len(nodes),
        total_edges=len(edges),
        languages=languages,
        nodes=nodes,
        edges=edges,
    )


@router.get("/files/{file_id}", response_model=FileContentOut)
def get_file_by_id(file_id: str, request: Request) -> FileContentOut:
    owner_id = resolve_owner_id(request)
    row = request.app.state.db.get_file_by_id(file_id, owner_id=owner_id)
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
    owner_id = resolve_owner_id(request)
    if db.get_repository(repo_id, owner_id=owner_id) is None:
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
