"""Tests for path/secret security, local & GitHub connectors, manifests, and incremental indexing."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.config.settings import Settings
from app.database.db import Database
from app.ingestion import (
    GitHubIngestionError,
    RepositoryIndexer,
    build_repo_structure_tree,
    detect_language,
    get_git_commit_sha,
    ingest_github_repository,
    ingest_local_repository,
    is_allowed_extension,
    is_binary_bytes,
    is_excluded_dir,
    is_excluded_filename,
    normalize_and_validate_path,
    parse_github_url,
)
from app.models.schemas import CodeChunkOut, FileRecordOut

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "reposage_embedding_provider": "hash",
        "reposage_embedding_model": "hash-test-v1",
        "reposage_embedding_dim": 16,
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def test_normalize_and_validate_path_blocks_traversal(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    inside = root / "app" / "main.py"
    inside.parent.mkdir(parents=True)
    inside.write_text("print('ok')\n", encoding="utf-8")

    assert normalize_and_validate_path(root, inside) == inside.resolve()
    assert normalize_and_validate_path(root, Path("app/main.py")) == inside.resolve()

    with pytest.raises(ValueError):
        normalize_and_validate_path(root, root / ".." / "secret.txt")
    with pytest.raises(ValueError):
        normalize_and_validate_path(root, Path("../../etc/passwd"))


def test_normalize_and_validate_path_blocks_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    outside = tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    secret_file = outside / "secret.py"
    secret_file.write_text("API_KEY = 'nope'\n", encoding="utf-8")

    link = root / "escape.py"
    try:
        link.symlink_to(secret_file)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host.")

    with pytest.raises(ValueError):
        normalize_and_validate_path(root, link)

    # Local ingestion must skip the escaping symlink rather than reading outside content.
    result = ingest_local_repository("repo-1", root, _make_settings())
    assert result.files == []
    assert any(s["reason"] == "symlink_escape" for s in result.skipped)


def test_security_filters_and_language_detection() -> None:
    settings = _make_settings()
    assert is_excluded_dir("node_modules", settings.excluded_dirs)
    assert is_excluded_dir("__PYCACHE__", settings.excluded_dirs)
    assert not is_excluded_dir("app", settings.excluded_dirs)

    for bad_name in (".env", ".env.local", "prod.key", "cert.pem", "my_secret.json", "credentials.yaml", "bundle.min.js", "package-lock.json", "uv.lock"):
        assert is_excluded_filename(bad_name, settings.excluded_file_patterns), bad_name
    assert not is_excluded_filename("router.py", settings.excluded_file_patterns)
    assert not is_excluded_filename(".env.example", settings.excluded_file_patterns)

    assert is_allowed_extension(Path("a.py"), settings.allowed_extensions)
    assert is_allowed_extension(Path("a.TSX"), settings.allowed_extensions)
    assert is_allowed_extension(Path("main.cjs"), settings.allowed_extensions)
    assert is_allowed_extension(Path("util.mjs"), settings.allowed_extensions)
    assert is_allowed_extension(Path("run.sh"), settings.allowed_extensions)
    assert not is_allowed_extension(Path("a.exe"), settings.allowed_extensions)
    assert not is_allowed_extension(Path("Makefile"), settings.allowed_extensions)

    assert is_binary_bytes(b"abc\x00def")
    assert not is_binary_bytes(b"def hello():\n    return 1\n")

    assert detect_language(Path("main.py")) == "python"
    assert detect_language(Path("client.ts")) == "typescript"
    assert detect_language(Path("App.tsx")) == "tsx"
    assert detect_language(Path("util.js")) == "javascript"
    assert detect_language(Path("README.md")) == "markdown"
    assert detect_language(Path("notes.txt")) == "text"
    assert detect_language(Path("data.json")) == "json"
    assert detect_language(Path("cfg.yaml")) == "yaml"
    assert detect_language(Path("pyproject.toml")) == "toml"
    assert detect_language(Path("schema.sql")) == "sql"
    assert detect_language(Path("index.html")) == "html"
    assert detect_language(Path("styles.css")) == "css"
    assert detect_language(Path("run.sh")) == "shell"
    assert detect_language(Path("main.cjs")) == "javascript"
    assert detect_language(Path("blob.bin")) == "unknown"


def test_local_ingestion_filters_secrets_binaries_and_enforces_limits(tmp_path: Path) -> None:
    repo = tmp_path / "sample"
    repo.mkdir()
    (repo / "ok.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (repo / ".env").write_text("GEMINI_API_KEY=should_never_be_indexed\n", encoding="utf-8")
    (repo / "private.key").write_text("KEYDATA\n", encoding="utf-8")
    (repo / "my_secret.py").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "binary.py").write_bytes(b"hello\x00world")
    (repo / "big.py").write_text("x = 1\n" * 600, encoding="utf-8")
    (repo / "second.py").write_text("def other():\n    return 2\n", encoding="utf-8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "dep.js").write_text("export const x = 1;\n", encoding="utf-8")

    settings = _make_settings(reposage_max_file_bytes=1024, reposage_max_files=2)
    result = ingest_local_repository("r1", repo, settings)
    paths = [f.path for f in result.files]
    assert paths == ["ok.py", "second.py"]

    reasons = {item["path"]: item["reason"] for item in result.skipped}
    assert reasons[".env"] == "excluded_filename"
    assert reasons["private.key"] == "excluded_filename"
    assert reasons["my_secret.py"] == "excluded_filename"
    assert reasons["binary.py"] == "binary_file"
    assert reasons["big.py"] == "file_too_large"
    assert reasons["node_modules"] == "excluded_dir"

    # Deterministic fallback SHA when not a git repo
    result2 = ingest_local_repository("r1", repo, settings)
    assert result.commit_sha.startswith("sha-")
    assert result.commit_sha == result2.commit_sha
    assert result.manifest["summary"]["file_count"] == 2
    assert json.dumps(result.manifest)


def test_local_ingestion_max_total_bytes(tmp_path: Path) -> None:
    repo = tmp_path / "total_cap"
    repo.mkdir()
    (repo / "a.py").write_text("a = '1'\n" * 100, encoding="utf-8")
    (repo / "b.py").write_text("b = '2'\n" * 100, encoding="utf-8")
    settings = _make_settings(reposage_max_file_bytes=2048, reposage_max_total_bytes=1024)
    result = ingest_local_repository("r2", repo, settings)
    assert [f.path for f in result.files] == ["a.py"]
    assert any(s["path"] == "b.py" and s["reason"] == "max_total_bytes_exceeded" for s in result.skipped)


def test_local_ingestion_rejects_missing_dir(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ingest_local_repository("missing", tmp_path / "does_not_exist", _make_settings())


def test_get_git_commit_sha(tmp_path: Path) -> None:
    non_git = tmp_path / "plain"
    non_git.mkdir()
    assert get_git_commit_sha(non_git) is None

    git_dir = tmp_path / "git_repo"
    git_dir.mkdir()
    try:
        subprocess.run(["git", "init"], cwd=git_dir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=git_dir, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=git_dir, check=True)
        (git_dir / "main.py").write_text("print('hi')\n", encoding="utf-8")
        subprocess.run(["git", "add", "main.py"], cwd=git_dir, check=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=git_dir, check=True, capture_output=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip("git CLI not available for commit SHA test.")

    sha = get_git_commit_sha(git_dir)
    assert sha is not None and len(sha) >= 7


def test_build_repo_structure_tree() -> None:
    files = [
        FileRecordOut(id="1", snapshot_id="s", path="zebra.py", language="python", size_bytes=10, sha256="a", indexing_status="indexed"),
        FileRecordOut(id="2", snapshot_id="s", path="app/routes.py", language="python", size_bytes=20, sha256="b", indexing_status="indexed"),
        FileRecordOut(id="3", snapshot_id="s", path="frontend/src/App.tsx", language="tsx", size_bytes=30, sha256="c", indexing_status="indexed"),
    ]
    structure = build_repo_structure_tree(files, "repo-x", "abc123")
    assert structure.total_files == 3
    assert structure.languages == {"python": 2, "tsx": 1}
    assert structure.entry_points == ["app/routes.py", "frontend/src/App.tsx"]
    # Dirs sorted before files
    assert [node.node_type for node in structure.tree] == ["dir", "dir", "file"]
    assert [node.name for node in structure.tree] == ["app", "frontend", "zebra.py"]


def test_incremental_indexing_reuses_unchanged_and_drops_deleted(tmp_path: Path) -> None:
    repo_dir = tmp_path / "inc_repo"
    repo_dir.mkdir()
    (repo_dir / "keep.py").write_text("def keep_fn():\n    return 1\n", encoding="utf-8")
    (repo_dir / "change.py").write_text("def old_fn():\n    return 2\n", encoding="utf-8")
    (repo_dir / "delete_me.py").write_text("def gone_fn():\n    return 3\n", encoding="utf-8")

    db = Database(":memory:")
    db.create_repository(
        repo_id="inc1",
        name="inc_repo",
        source_type="local",
        path_or_url=str(repo_dir),
    )
    settings = _make_settings()
    seen_batches: list[list[CodeChunkOut]] = []
    indexer = RepositoryIndexer(
        db=db,
        settings=settings,
        vector_writer=lambda chunks: seen_batches.append(chunks),
    )

    snap1 = indexer.index_repository("inc1")
    assert snap1.status == "completed"
    assert snap1.file_count == 3
    m1 = json.loads(snap1.manifest_json or "{}")
    assert m1["incremental"]["parsed_files"] == 3
    assert m1["incremental"]["reused_files"] == 0
    assert len(seen_batches) == 1

    # Modify one file, delete one file, leave one unchanged
    (repo_dir / "change.py").write_text("def new_fn():\n    return 99\n", encoding="utf-8")
    (repo_dir / "delete_me.py").unlink()

    snap2 = indexer.index_repository("inc1")
    assert snap2.status == "completed"
    assert snap2.id != snap1.id
    assert snap2.file_count == 2
    m2 = json.loads(snap2.manifest_json or "{}")
    assert m2["incremental"]["reused_files"] == 1
    assert m2["incremental"]["parsed_files"] == 1
    assert m2["incremental"]["deleted_files"] == 1

    snap2_paths = {f.path for f in db.list_files_for_snapshot(snap2.id)}
    assert snap2_paths == {"keep.py", "change.py"}
    snap2_syms = {s.name for s in db.get_symbols_for_snapshot(snap2.id)}
    assert "keep_fn" in snap2_syms
    assert "new_fn" in snap2_syms
    assert "old_fn" not in snap2_syms
    assert "gone_fn" not in snap2_syms

    # force_full disables reuse
    snap3 = indexer.index_repository("inc1", force_full=True)
    m3 = json.loads(snap3.manifest_json or "{}")
    assert m3["incremental"]["reused_files"] == 0
    assert m3["incremental"]["parsed_files"] == 2
    db.close()


def test_parse_github_url_strict() -> None:
    assert parse_github_url("https://github.com/octocat/hello-world") == ("octocat", "hello-world")
    assert parse_github_url("https://github.com/octocat/hello-world.git") == ("octocat", "hello-world")
    assert parse_github_url("https://github.com/octocat/hello-world/") == ("octocat", "hello-world")

    for bad in (
        "http://github.com/octocat/hello-world",
        "https://evil.com/octocat/hello-world",
        "https://github.com/octocat",
        "https://github.com/octocat/repo/extra",
        "https://github.com/octocat/repo?tab=readme",
    ):
        with pytest.raises(GitHubIngestionError):
            parse_github_url(bad)


def test_github_connector_normal_and_truncated_tree() -> None:
    app_py = base64.b64encode(b"def hello():\n    return 'world'\n").decode("ascii")
    env_txt = base64.b64encode(b"SECRET=nope\n").decode("ascii")
    bin_blob = base64.b64encode(b"abc\x00def").decode("ascii")

    def _handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/acme/demo":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/repos/acme/demo/commits/main":
            return httpx.Response(200, json={"sha": "deadbeef1234", "commit": {"tree": {"sha": "tree-root"}}})
        if path == "/repos/acme/demo/git/trees/tree-root" and request.url.params.get("recursive") == "1":
            # Force truncated fallback path!
            return httpx.Response(200, json={"truncated": True, "tree": []})
        if path == "/repos/acme/demo/git/trees/tree-root":
            return httpx.Response(
                200,
                json={
                    "truncated": False,
                    "tree": [
                        {"path": "src", "type": "tree", "sha": "tree-src"},
                        {"path": "node_modules", "type": "tree", "sha": "tree-nm"},
                        {"path": ".env", "type": "blob", "sha": "blob-env", "size": 12},
                    ],
                },
            )
        if path == "/repos/acme/demo/git/trees/tree-src":
            return httpx.Response(
                200,
                json={
                    "truncated": False,
                    "tree": [
                        {"path": "app.py", "type": "blob", "sha": "blob-app", "size": 31},
                        {"path": "raw.py", "type": "blob", "sha": "blob-bin", "size": 7},
                    ],
                },
            )
        if path == "/repos/acme/demo/git/blobs/blob-app":
            return httpx.Response(200, json={"encoding": "base64", "content": app_py})
        if path == "/repos/acme/demo/git/blobs/blob-env":
            return httpx.Response(200, json={"encoding": "base64", "content": env_txt})
        if path == "/repos/acme/demo/git/blobs/blob-bin":
            return httpx.Response(200, json={"encoding": "base64", "content": bin_blob})
        return httpx.Response(404, json={"message": "Not Found"})

    transport = httpx.MockTransport(_handler)
    with httpx.Client(transport=transport) as client:
        result = ingest_github_repository(
            "gh-1",
            "https://github.com/acme/demo",
            _make_settings(),
            http_client=client,
        )

    assert result.commit_sha == "deadbeef1234"
    assert [f.path for f in result.files] == ["src/app.py"]
    assert result.files[0].language == "python"
    reasons = {s["path"]: s["reason"] for s in result.skipped}
    assert reasons[".env"] == "excluded_filename"
    assert reasons["src/raw.py"] == "binary_file"


def test_github_connector_rate_limit_and_token_safety() -> None:
    secret_tok = "ghp_super_secret_token_value_12345"

    def _rate_limited(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "9999999999"},
            json={"message": "API rate limit exceeded"},
        )

    settings = _make_settings(github_token=SecretStr(secret_tok))
    with httpx.Client(transport=httpx.MockTransport(_rate_limited)) as client:
        with pytest.raises(GitHubIngestionError) as exc_info:
            ingest_github_repository("gh-rl", "https://github.com/acme/demo", settings, http_client=client)
    assert "rate limit" in str(exc_info.value).lower()
    assert exc_info.value.status_code == 429
    assert secret_tok not in str(exc_info.value)

    def _too_many(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"message": "Too many requests"})

    with httpx.Client(transport=httpx.MockTransport(_too_many)) as client:
        with pytest.raises(GitHubIngestionError) as exc_429:
            ingest_github_repository("gh-429", "https://github.com/acme/demo", settings, http_client=client)
    assert exc_429.value.status_code == 429

    def _unauth(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "Bad credentials"})

    with httpx.Client(transport=httpx.MockTransport(_unauth)) as client:
        with pytest.raises(GitHubIngestionError) as exc_401:
            ingest_github_repository("gh-401", "https://github.com/acme/demo", settings, http_client=client)
    assert exc_401.value.status_code == 401

    def _not_found(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "Not Found"})

    with httpx.Client(transport=httpx.MockTransport(_not_found)) as client:
        with pytest.raises(GitHubIngestionError) as exc_404:
            ingest_github_repository("gh-404", "https://github.com/acme/missing", settings, http_client=client)
    assert exc_404.value.status_code == 404


def test_github_connector_raw_content_and_blob_fallback() -> None:
    requested_urls: list[str] = []
    fallback_b64 = base64.b64encode(b"export const ok = true;\n").decode("ascii")

    def _handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        requested_urls.append(url_str)
        host = request.url.host
        path = request.url.path

        if host == "api.github.com":
            if path == "/repos/acme/demo":
                return httpx.Response(200, json={"default_branch": "main", "private": False})
            if path == "/repos/acme/demo/commits/main":
                return httpx.Response(
                    200,
                    json={"sha": "abc123def456", "commit": {"tree": {"sha": "root-tree"}}},
                )
            if path == "/repos/acme/demo/git/trees/root-tree":
                return httpx.Response(
                    200,
                    json={
                        "truncated": False,
                        "tree": [
                            {"path": "src/main.cjs", "type": "blob", "sha": "blob-cjs", "size": 25},
                            {"path": "src/fallback.js", "type": "blob", "sha": "blob-fb", "size": 24},
                        ],
                    },
                )
            if path == "/repos/acme/demo/git/blobs/blob-fb":
                return httpx.Response(200, json={"encoding": "base64", "content": fallback_b64})

        if host == "raw.githubusercontent.com":
            assert "Authorization" not in request.headers
            if path == "/acme/demo/abc123def456/src/main.cjs":
                return httpx.Response(200, content=b"module.exports = () => 1;\n")
            if path == "/acme/demo/abc123def456/src/fallback.js":
                return httpx.Response(404)

        return httpx.Response(404, json={"message": "Not Found"})

    transport = httpx.MockTransport(_handler)
    with httpx.Client(transport=transport) as client:
        result = ingest_github_repository(
            "gh-raw",
            "https://github.com/acme/demo",
            _make_settings(),
            http_client=client,
            prefer_raw_content=True,
        )

    assert [f.path for f in result.files] == ["src/fallback.js", "src/main.cjs"]
    assert any("raw.githubusercontent.com/acme/demo/abc123def456/src/main.cjs" in u for u in requested_urls)
    assert any("api.github.com/repos/acme/demo/git/blobs/blob-fb" in u for u in requested_urls)


def test_index_demo_repo_end_to_end() -> None:
    db = Database(":memory:")
    db.create_repository(
        repo_id="demo",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    snap = RepositoryIndexer(db=db, settings=_make_settings()).index_repository("demo")
    assert snap.status == "completed"
    assert snap.file_count >= 10
    assert snap.symbol_count >= 10
    assert snap.chunk_count >= 10
    assert snap.relationship_count >= 15
    files = {f.path for f in db.list_files_for_snapshot(snap.id)}
    assert "app/router.py" in files
    assert "frontend/src/apiClient.ts" in files
    assert ".env" not in files
    db.close()
