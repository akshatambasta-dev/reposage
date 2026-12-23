"""End-to-end FastAPI tests covering health, repositories, indexing, chat, SSE streaming, and evals."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.llm.provider import MockLLMProvider
from app.main import create_app
from app.retrieval.embeddings import HashEmbeddingProvider

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _make_client(tmp_path: Path) -> TestClient:
    settings = Settings(
        reposage_db_path=tmp_path / "api.db",
        reposage_embedding_provider="hash",
        reposage_embedding_dim=256,
        reposage_llm_provider="mock",
    )
    app = create_app(
        settings_override=settings,
        embedding_provider=HashEmbeddingProvider(dimension=256),
        llm_provider=MockLLMProvider(),
        qdrant_path_override=":memory:",
    )
    return TestClient(app)


def test_full_api_lifecycle_and_sse_stream(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        # 1. Health
        h = client.get("/api/health")
        assert h.status_code == 200
        h_data = h.json()
        assert h_data["status"] == "ok"
        assert h_data["database"] == "ok"
        assert h_data["vector_store"] == "ok"
        assert "gemini_api_key" not in str(h_data).lower()

        # 2. Invalid local path rejected with 400
        bad = client.post(
            "/api/repositories",
            json={"source_type": "local", "path_or_url": str(tmp_path / "nonexistent")},
        )
        assert bad.status_code == 400

        # 3. Register and index demo_repo
        reg = client.post(
            "/api/repositories",
            json={"name": "demo", "source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]

        idx = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
        assert idx.status_code == 200
        snap = idx.json()
        assert snap["status"] == "completed"
        assert snap["file_count"] >= 9

        # 4. Status & structure
        status_resp = client.get(f"/api/repositories/{repo_id}/status")
        assert status_resp.status_code == 200
        assert status_resp.json()["status"] == "completed"

        struct_resp = client.get(f"/api/repositories/{repo_id}/structure")
        assert struct_resp.status_code == 200
        assert struct_resp.json()["total_files"] >= 9

        # 4b. Interactive repository web graph
        graph_resp = client.get(f"/api/repositories/{repo_id}/graph")
        assert graph_resp.status_code == 200
        graph = graph_resp.json()
        assert graph["repository_id"] == repo_id
        assert graph["total_nodes"] == len(graph["nodes"])
        assert graph["total_edges"] == len(graph["edges"])
        kinds = {n["kind"] for n in graph["nodes"]}
        assert {"repo", "dir", "file", "route"}.issubset(kinds)
        edge_types = {e["type"] for e in graph["edges"]}
        assert "CONTAINS" in edge_types
        assert "ROUTE_HANDLES" in edge_types
        assert any(t in edge_types for t in ("IMPORTS", "CALLS", "TESTS"))

        # 5. File viewer by path and file_id
        f_by_path = client.get(f"/api/repositories/{repo_id}/file", params={"path": "app/auth.py"})
        assert f_by_path.status_code == 200
        file_id = f_by_path.json()["file_id"]
        assert "verify_api_token" in f_by_path.json()["content"]

        f_by_id = client.get(f"/api/files/{file_id}")
        assert f_by_id.status_code == 200
        assert f_by_id.json()["path"] == "app/auth.py"

        # 6. Sync chat & persisted investigation trace
        chat_resp = client.post(
            "/api/chat",
            json={
                "repository_id": repo_id,
                "question": "Where is verify_api_token defined?",
                "retrieval_mode": "hybrid_graph",
                "top_k": 5,
            },
        )
        assert chat_resp.status_code == 200
        chat_data = chat_resp.json()
        assert chat_data["status"] == "ok"
        assert any(c["verified"] for c in chat_data["citations"])
        trace_id = chat_data["trace_id"]

        trc = client.get(f"/api/investigations/{trace_id}")
        assert trc.status_code == 200
        assert trc.json()["trace_id"] == trace_id

        # 7. SSE streaming chat
        with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "repository_id": repo_id,
                "question": "How does route_request handle destructive actions?",
                "retrieval_mode": "hybrid",
                "top_k": 4,
            },
        ) as stream_resp:
            assert stream_resp.status_code == 200
            assert "text/event-stream" in stream_resp.headers["content-type"]
            body = "".join(stream_resp.iter_text())
        assert "event: step" in body
        assert "event: result" in body

        # 8. Evaluation datasets endpoint
        ds = client.get("/api/evaluations/datasets")
        assert ds.status_code == 200
        assert "demo_repo_eval.json" in ds.json()


def test_index_github_error_returns_clean_http_status(tmp_path: Path, monkeypatch) -> None:
    from app.ingestion.github_connector import GitHubIngestionError

    with _make_client(tmp_path) as client:
        reg = client.post(
            "/api/repositories",
            json={
                "name": "acme/demo",
                "source_type": "github",
                "path_or_url": "https://github.com/acme/demo",
            },
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]

        for code, msg in ((429, "GitHub API rate limit exceeded."), (404, "Repository not found.")):
            def _raise(*_args, _c=code, _m=msg, **_kwargs):
                raise GitHubIngestionError(_m, status_code=_c)

            monkeypatch.setattr(client.app.state.indexer, "index_repository", _raise)  # type: ignore[attr-defined]
            resp = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
            assert resp.status_code == code
            assert msg in resp.json()["detail"]


def test_graph_resolves_relative_js_and_python_imports(tmp_path: Path) -> None:
    mini = tmp_path / "mini_repo"
    (mini / "src" / "components").mkdir(parents=True)
    (mini / "src" / "data").mkdir(parents=True)
    (mini / "pkg").mkdir(parents=True)

    (mini / "src" / "data" / "portfolioData.ts").write_text(
        "export const projects = ['RepoSage'];\n", encoding="utf-8"
    )
    (mini / "src" / "components" / "Hero.tsx").write_text(
        "import { projects } from '../data/portfolioData';\nexport function Hero() { return projects.length; }\n",
        encoding="utf-8",
    )
    (mini / "src" / "App.tsx").write_text(
        "import { Hero } from './components/Hero';\nexport function App() { return Hero(); }\n",
        encoding="utf-8",
    )
    (mini / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (mini / "pkg" / "analyzer.py").write_text("def analyze():\n    return 42\n", encoding="utf-8")
    (mini / "pkg" / "main.py").write_text(
        "from .analyzer import analyze\ndef run():\n    return analyze()\n", encoding="utf-8"
    )

    with _make_client(tmp_path) as client:
        reg = client.post(
            "/api/repositories",
            json={"name": "mini", "source_type": "local", "path_or_url": str(mini)},
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]
        idx = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
        assert idx.status_code == 200

        graph = client.get(f"/api/repositories/{repo_id}/graph").json()
        import_edges = {
            (e["source"], e["target"]) for e in graph["edges"] if e["type"] == "IMPORTS"
        }
        assert ("file:src/App.tsx", "file:src/components/Hero.tsx") in import_edges
        assert ("file:src/components/Hero.tsx", "file:src/data/portfolioData.ts") in import_edges
        assert ("file:pkg/main.py", "file:pkg/analyzer.py") in import_edges
