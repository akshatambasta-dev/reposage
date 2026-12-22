"""Integration tests for SQLite FTS5 search and lightweight code graph queries."""

from __future__ import annotations

from pathlib import Path

from app.config.settings import Settings
from app.database.db import Database
from app.ingestion import RepositoryIndexer

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _index_demo(db: Database) -> tuple[str, str]:
    db.create_repository(
        repo_id="demo-graph",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    settings = Settings(
        reposage_embedding_provider="hash",
        reposage_embedding_model="hash-test-v1",
        reposage_embedding_dim=16,
    )
    snap = RepositoryIndexer(db=db, settings=settings).index_repository("demo-graph")
    return snap.id, snap.commit_sha


def test_fts_search_handles_punctuation_and_finds_symbols() -> None:
    db = Database(":memory:")
    _snap_id, commit_sha = _index_demo(db)

    hits = db.fts_search(
        repository_id="demo-graph",
        commit_sha=commit_sha,
        query="/api/voice-command?",
        limit=10,
    )
    assert len(hits) > 0
    hit_files = {chunk.file_path for chunk, _score in hits}
    assert "app/routes.py" in hit_files or "frontend/src/apiClient.ts" in hit_files

    destructive_hits = db.fts_search(
        repository_id="demo-graph",
        commit_sha=commit_sha,
        query="where does the app handle potentially destructive actions?",
        limit=10,
    )
    assert any(chunk.file_path == "app/safety.py" for chunk, _score in destructive_hits)

    # Pure punctuation must never raise sqlite OperationalError.
    assert db.fts_search(repository_id="demo-graph", commit_sha=commit_sha, query="!!! ??? ()", limit=5) == []
    db.close()


def test_graph_queries_on_demo_repo() -> None:
    db = Database(":memory:")
    snap_id, _commit_sha = _index_demo(db)

    imports = db.list_imports(snap_id, file_path="app/router.py")
    import_targets = {r.target_symbol for r in imports}
    assert "app.auth.verify_api_token" in import_targets
    assert "app.safety.is_destructive_action" in import_targets
    assert "app.local_fallback.LocalFallbackEngine" in import_targets

    callers = db.get_callers(snap_id, "route_request")
    assert any(r.file_path == "app/routes.py" and r.source_symbol == "handle_voice_command" for r in callers)

    callees = db.get_callees(snap_id, "route_request")
    callee_targets = {r.target_symbol for r in callees}
    assert "verify_api_token" in callee_targets
    assert "is_destructive_action" in callee_targets

    refs = db.find_references(snap_id, "CloudUnavailableError")
    assert any(r.file_path == "app/router.py" for r in refs)

    tests = db.search_tests(snap_id, "route_request")
    assert len(tests) >= 1
    assert any(r.file_path == "tests/test_router.py" for r in tests)

    rels = db.get_relationships_for_snapshot(snap_id, file_path="app/routes.py")
    assert any(
        r.type == "ROUTE_HANDLES"
        and r.source_symbol == "POST /api/voice-command"
        and r.target_symbol == "handle_voice_command"
        for r in rels
    )
    db.close()
