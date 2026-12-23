"""Regression tests for BYOK, public mode, session isolation, async indexing, rate limiting, Gemini embeddings, and Qdrant cloud mode."""

from __future__ import annotations

import math
import time
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.api.request_context import SlidingWindowRateLimiter
from app.config.settings import Settings
from app.llm.provider import LLMResult
from app.main import create_app
from app.retrieval.embeddings import GeminiEmbeddingProvider, HashEmbeddingProvider
from app.retrieval.vector_store import QdrantVectorStore

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _make_client(tmp_path: Path, **settings_overrides: object) -> TestClient:
    defaults: dict[str, object] = {
        "reposage_db_path": tmp_path / "prod.db",
        "reposage_embedding_provider": "hash",
        "reposage_embedding_dim": 128,
        "reposage_llm_provider": "gemini",
        "reposage_rate_limit_enabled": False,
    }
    defaults.update(settings_overrides)
    settings = Settings(_env_file=None, **defaults)  # type: ignore[arg-type]
    app = create_app(
        settings_override=settings,
        embedding_provider=HashEmbeddingProvider(dimension=128),
        qdrant_path_override=":memory:",
    )
    return TestClient(app)


def test_public_mode_health_blocks_local_and_requires_byok(tmp_path: Path) -> None:
    with _make_client(tmp_path, reposage_public_mode=True) as client:
        root = client.get("/")
        assert root.status_code == 200
        assert root.json()["status"] == "ok"

        health = client.get("/api/health").json()
        assert health["public_mode"] is True
        assert health["byok_supported"] is True
        assert health["vector_store_mode"] == "memory"

        local_resp = client.post(
            "/api/repositories",
            json={"source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        assert local_resp.status_code == 403
        assert "public" in local_resp.json()["detail"].lower()

        gh_resp = client.post(
            "/api/repositories",
            json={
                "name": "acme/demo",
                "source_type": "github",
                "path_or_url": "https://github.com/acme/demo",
                "access_scope": "public_github",
            },
        )
        assert gh_resp.status_code == 201
        repo_id = gh_resp.json()["id"]

        no_key = client.post(
            "/api/chat",
            json={"repository_id": repo_id, "question": "What does this do?"},
        )
        assert no_key.status_code == 400
        assert "gemini api key" in no_key.json()["detail"].lower()

        no_key_stream = client.post(
            "/api/chat/stream",
            json={"repository_id": repo_id, "question": "What does this do?"},
        )
        assert no_key_stream.status_code == 400


def test_byok_gemini_key_used_per_request_and_never_persisted(tmp_path: Path, monkeypatch) -> None:
    from app.api import chat as chat_api

    byok_secret = "AQ.BYOK-TEST-KEY-NEVER-STORE-999999"
    seen_keys: list[str] = []

    class _FakeByokLLM:
        provider_name = "gemini"
        model_id = "gemini-3.5-flash-lite"

        def __init__(self, *, api_key: str, **_kwargs: object) -> None:
            seen_keys.append(api_key)

        def generate(self, *_args: object, **_kwargs: object) -> LLMResult:
            return LLMResult(
                text="**Short Answer**\nAuth checks bearer tokens [app/auth.py:12-16].",
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={"input_tokens": 12, "output_tokens": 10, "total_tokens": 22},
                latency_ms=5.0,
            )

    monkeypatch.setattr(chat_api, "GeminiLLMProvider", _FakeByokLLM)

    with _make_client(tmp_path, reposage_public_mode=False) as client:
        reg = client.post(
            "/api/repositories",
            json={"name": "demo", "source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]
        idx = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
        assert idx.status_code == 200

        chat_resp = client.post(
            "/api/chat",
            headers={"X-Gemini-API-Key": byok_secret},
            json={
                "repository_id": repo_id,
                "question": "Where is verify_api_token defined?",
                "retrieval_mode": "hybrid_graph",
                "top_k": 5,
            },
        )
        assert chat_resp.status_code == 200
        assert byok_secret in seen_keys
        assert byok_secret not in chat_resp.text
        trace_id = chat_resp.json()["trace_id"]

        # Confirm key is absent from persisted trace and raw SQLite file
        trc = client.get(f"/api/investigations/{trace_id}")
        assert trc.status_code == 200
        assert byok_secret not in trc.text
        db_bytes = (tmp_path / "prod.db").read_bytes()
        assert byok_secret.encode("utf-8") not in db_bytes

        # Confirm SSE stream also routes through BYOK key cleanly
        with client.stream(
            "POST",
            "/api/chat/stream",
            headers={"X-Gemini-API-Key": byok_secret},
            json={
                "repository_id": repo_id,
                "question": "Where is verify_api_token defined?",
                "retrieval_mode": "hybrid_graph",
                "top_k": 4,
            },
        ) as sr:
            assert sr.status_code == 200
            stream_body = "".join(sr.iter_text())
        assert "event: result" in stream_body
        assert byok_secret not in stream_body
        assert len(seen_keys) == 2


def test_session_tenant_isolation_across_endpoints(tmp_path: Path) -> None:
    hdr_a = {"X-RepoSage-Session": "session_alpha_123456"}
    hdr_b = {"X-RepoSage-Session": "session_bravo_987654"}

    with _make_client(tmp_path, reposage_llm_provider="mock") as client:
        reg_a = client.post(
            "/api/repositories",
            headers=hdr_a,
            json={"name": "repo-a", "source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        assert reg_a.status_code == 201
        repo_a = reg_a.json()["id"]
        idx_a = client.post(f"/api/repositories/{repo_a}/index", headers=hdr_a, json={})
        assert idx_a.status_code == 200

        file_a_resp = client.get(
            f"/api/repositories/{repo_a}/file",
            headers=hdr_a,
            params={"path": "app/auth.py"},
        )
        assert file_a_resp.status_code == 200
        file_a_id = file_a_resp.json()["file_id"]

        chat_a = client.post(
            "/api/chat",
            headers=hdr_a,
            json={"repository_id": repo_a, "question": "Where is verify_api_token defined?"},
        )
        assert chat_a.status_code == 200
        trace_a = chat_a.json()["trace_id"]

        # Session B must see zero repos and get 404 on every Session A resource
        assert client.get("/api/repositories", headers=hdr_b).json() == []
        assert client.get(f"/api/repositories/{repo_a}/status", headers=hdr_b).status_code == 404
        assert client.get(f"/api/repositories/{repo_a}/structure", headers=hdr_b).status_code == 404
        assert client.get(f"/api/repositories/{repo_a}/graph", headers=hdr_b).status_code == 404
        assert client.get(f"/api/files/{file_a_id}", headers=hdr_b).status_code == 404
        assert (
            client.get(
                f"/api/repositories/{repo_a}/file",
                headers=hdr_b,
                params={"path": "app/auth.py"},
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/api/chat",
                headers=hdr_b,
                json={"repository_id": repo_a, "question": "Where is verify_api_token defined?"},
            ).status_code
            == 404
        )
        assert client.get(f"/api/investigations/{trace_a}", headers=hdr_b).status_code == 404


def test_async_background_indexing_and_deduplication(tmp_path: Path) -> None:
    with _make_client(tmp_path, reposage_llm_provider="mock") as client:
        reg = client.post(
            "/api/repositories",
            json={"name": "async-demo", "source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        assert reg.status_code == 201
        repo_id = reg.json()["id"]

        # Unit check on duplicate enqueue guard
        indexer = client.app.state.indexer  # type: ignore[attr-defined]
        snap1, created1 = indexer.enqueue_index(repo_id, force_full=True)
        assert created1 is True
        assert snap1.status == "queued"
        snap2, created2 = indexer.enqueue_index(repo_id, force_full=True)
        assert created2 is False
        assert snap2.id == snap1.id

        # Execute queued job to completion
        completed = indexer.run_queued_index(snap1.id, repo_id, force_full=True)
        assert completed is not None
        assert completed.status == "completed"
        assert completed.file_count >= 9

        # API background=True returns 202 and completes in BackgroundTasks
        resp = client.post(
            f"/api/repositories/{repo_id}/index",
            json={"force_full": False, "background": True},
        )
        assert resp.status_code == 202
        final_status = None
        for _ in range(40):
            st = client.get(f"/api/repositories/{repo_id}/status").json()
            final_status = st["status"]
            if final_status in ("completed", "partial", "failed"):
                break
            time.sleep(0.05)
        assert final_status == "completed"


def test_rate_limiter_unit_and_api_429(tmp_path: Path) -> None:
    limiter = SlidingWindowRateLimiter()
    assert limiter.check("chat", "1.2.3.4", limit=2, window_seconds=60) == (True, 0)
    assert limiter.check("chat", "1.2.3.4", limit=2, window_seconds=60) == (True, 0)
    allowed, retry_after = limiter.check("chat", "1.2.3.4", limit=2, window_seconds=60)
    assert allowed is False
    assert retry_after >= 1

    with _make_client(
        tmp_path,
        reposage_llm_provider="mock",
        reposage_rate_limit_enabled=True,
        reposage_rate_limit_index_per_hour=1,
    ) as client:
        reg = client.post(
            "/api/repositories",
            json={"name": "rl", "source_type": "local", "path_or_url": str(DEMO_REPO_PATH)},
        )
        repo_id = reg.json()["id"]
        first = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
        assert first.status_code == 200
        second = client.post(f"/api/repositories/{repo_id}/index", json={"force_full": True})
        assert second.status_code == 429
        assert int(second.headers["Retry-After"]) >= 1


def test_gemini_embedding_provider_task_types_batching_and_norm() -> None:
    calls: list[dict[str, object]] = []

    class _FakeModels:
        def embed_content(self, *, model, contents, config):
            calls.append(
                {
                    "model": model,
                    "count": len(contents),
                    "task_type": getattr(config, "task_type", None),
                    "dim": getattr(config, "output_dimensionality", None),
                }
            )
            return SimpleNamespace(
                embeddings=[SimpleNamespace(values=[3.0, 4.0, 0.0, 0.0]) for _ in contents]
            )

    fake_client = SimpleNamespace(models=_FakeModels())
    provider = GeminiEmbeddingProvider(
        api_key="AQ.TEST-EMBED-KEY-12345",
        model_name="gemini-embedding-001",
        dimension=4,
        _client=fake_client,
    )

    doc_vecs = provider.embed_texts([f"doc {i}" for i in range(70)])
    assert len(doc_vecs) == 70
    assert [c["count"] for c in calls] == [64, 6]
    assert all(c["task_type"] == "RETRIEVAL_DOCUMENT" for c in calls)
    assert all(abs(math.sqrt(sum(v * v for v in vec)) - 1.0) < 1e-6 for vec in doc_vecs)

    q_vec = provider.embed_query("how does auth work?")
    assert calls[-1]["task_type"] == "CODE_RETRIEVAL_QUERY"
    assert abs(math.sqrt(sum(v * v for v in q_vec)) - 1.0) < 1e-6


def test_qdrant_vector_store_cloud_mode(monkeypatch) -> None:
    from app.retrieval import vector_store as vs_mod

    captured: dict[str, object] = {}

    class _FakeQdrantClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def get_collections(self):
            return SimpleNamespace(collections=[])

        def create_collection(self, **_kwargs):
            return None

        def close(self):
            return None

    monkeypatch.setattr(vs_mod, "QdrantClient", _FakeQdrantClient)
    store = QdrantVectorStore(
        embedder=HashEmbeddingProvider(dimension=32),
        url="https://example.qdrant.io",
        api_key="secret-qdrant-key",
    )
    assert store.mode == "cloud"
    assert captured["url"] == "https://example.qdrant.io"
    assert captured["api_key"] == "secret-qdrant-key"
    store.close()
