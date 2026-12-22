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
