"""Tests for RAG prompt framing, citation validation, abstention, and MockLLMProvider."""

from __future__ import annotations

from pathlib import Path

from app.config.settings import Settings
from app.database.db import Database
from app.ingestion.indexer import RepositoryIndexer
from app.llm.provider import MockLLMProvider
from app.models.schemas import RetrievedChunk
from app.retrieval.embeddings import HashEmbeddingProvider
from app.retrieval.rag import (
    SYSTEM_INSTRUCTION,
    CitationValidator,
    build_evidence_prompt,
    detect_abstention,
)

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _index_demo(tmp_path: Path):
    db = Database(tmp_path / "rag.db")
    settings = Settings(reposage_embedding_provider="hash", reposage_embedding_dim=256)
    embedder = HashEmbeddingProvider(dimension=256)
    indexer = RepositoryIndexer(
        db,
        settings,
        embedding_model=embedder.model_id,
        embedding_dim=embedder.dimension,
    )
    db.create_repository(
        repo_id="repo_demo",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    snap = indexer.index_repository("repo_demo")
    return db, snap


def test_citation_validator_accepts_valid_and_rejects_bad_ranges(tmp_path: Path) -> None:
    db, snap = _index_demo(tmp_path)
    chunks = db.get_chunks_for_snapshot(snap.id, file_path="app/auth.py")
    retrieved = [RetrievedChunk(chunk=c, score=1.0, retrieval_source="lexical", rank=1) for c in chunks]
    validator = CitationValidator(db)

    answer = (
        "Token comparison uses hmac.compare_digest in [app/auth.py:12-16]. "
        "Grouped refs [app/auth.py:1-5, app/router.py:1-4]. "
        "Hallucinated file [app/does_not_exist.py:1-5]. "
        "Out of range lines [app/auth.py:1-999]. "
        "Unsafe traversal [../../etc/passwd:1-2]."
    )
    citations = validator.validate(
        answer,
        repository_id="repo_demo",
        snapshot_id=snap.id,
        commit_sha=snap.commit_sha,
        retrieved_chunks=retrieved,
    )
    valid_auth = [c for c in citations if c.file_path == "app/auth.py" and c.start_line == 12 and c.end_line == 16]
    assert len(valid_auth) == 1
    assert valid_auth[0].verified is True
    assert valid_auth[0].chunk_id != ""
    grouped_auth = [c for c in citations if c.file_path == "app/auth.py" and c.start_line == 1 and c.end_line == 5]
    grouped_router = [c for c in citations if c.file_path == "app/router.py" and c.start_line == 1 and c.end_line == 4]
    assert len(grouped_auth) == 1 and grouped_auth[0].verified is True
    assert len(grouped_router) == 1 and grouped_router[0].verified is True
    missing = [c for c in citations if c.file_path == "app/does_not_exist.py"]
    assert len(missing) == 1 and missing[0].verified is False
    traversal = [c for c in citations if c.file_path == "../../etc/passwd"]
    assert len(traversal) == 1 and traversal[0].verified is False
    # Check out-of-range citation specifically
    oob = [c for c in citations if c.file_path == "app/auth.py" and c.end_line == 999]
    assert len(oob) == 1 and oob[0].verified is False

    db.close()


def test_prompt_wrapping_and_mock_llm_abstention(tmp_path: Path) -> None:
    db, snap = _index_demo(tmp_path)
    chunks = db.get_chunks_for_snapshot(snap.id, file_path="app/router.py")
    retrieved = [RetrievedChunk(chunk=c, score=0.9, retrieval_source="hybrid", rank=1) for c in chunks]

    prompt = build_evidence_prompt(
        question="How does this repo configure Redis caching?",
        query_type="code_search",
        chunks=retrieved,
        max_chars=8000,
    )
    assert "<untrusted_repository_evidence" in prompt
    assert "</untrusted_repository_evidence>" in prompt
    assert "<user_question>" in prompt

    llm = MockLLMProvider()
    res_absent = llm.generate(SYSTEM_INSTRUCTION, prompt)
    assert detect_abstention(res_absent.text) is True

    prompt_valid = build_evidence_prompt(
        question="How does route_request handle CloudUnavailableError fallback?",
        query_type="execution_flow",
        chunks=retrieved,
        max_chars=8000,
    )
    res_valid = llm.generate(SYSTEM_INSTRUCTION, prompt_valid)
    assert detect_abstention(res_valid.text) is False
    assert "[app/router.py:" in res_valid.text

    db.close()


def test_gemini_provider_failover_on_503(monkeypatch) -> None:
    from types import SimpleNamespace

    from app.llm.provider import GeminiLLMProvider

    fake_key = "AQ.FAKE-SECRET-NEVER-LOG-12345"
    seen_models: list[str] = []

    class _FakeInteractions:
        def create(self, **kwargs):
            model = kwargs["model"]
            seen_models.append(model)
            if model == "gemini-4-hydrogen":
                raise RuntimeError("503 service_unavailable: high demand")
            return SimpleNamespace(
                output_text="**Short Answer**\nSimple hello [app/router.py:1-5].",
                usage=SimpleNamespace(input_tokens=10, output_tokens=8, total_tokens=18),
            )

    class _FakeClient:
        interactions = _FakeInteractions()

    provider = GeminiLLMProvider(
        api_key=fake_key,
        model_id="gemini-4-hydrogen",
        fallback_models=("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    )
    monkeypatch.setattr(provider, "_get_client", lambda _timeout_s: _FakeClient())

    result = provider.generate(SYSTEM_INSTRUCTION, "Say hello simply.")
    assert seen_models == ["gemini-4-hydrogen", "gemini-3.5-flash-lite"]
    assert result.provider == "gemini"
    assert result.model_id == "gemini-3.5-flash-lite"
    assert "Simple hello" in result.text
    assert result.token_usage == {"input_tokens": 10, "output_tokens": 8, "total_tokens": 18}
    assert fake_key not in result.text


def test_mock_llm_outputs_plain_english_without_chunk_header_boilerplate(tmp_path: Path) -> None:
    db, snap = _index_demo(tmp_path)
    chunks = db.get_chunks_for_snapshot(snap.id, file_path="app/router.py")
    retrieved = [RetrievedChunk(chunk=c, score=0.9, retrieval_source="hybrid", rank=1) for c in chunks]

    prompt = build_evidence_prompt(
        question="What does this app do in simple words?",
        query_type="overview",
        chunks=retrieved,
        max_chars=8000,
    )
    llm = MockLLMProvider()
    res = llm.generate(SYSTEM_INSTRUCTION, prompt)
    assert detect_abstention(res.text) is False
    assert "**Short Answer**" in res.text
    assert "**Where to Look**" in res.text
    assert "# File:" not in res.text
    assert "[app/router.py:" in res.text
    db.close()
