"""Unit and integration tests for embeddings, Qdrant isolation, RRF, and hybrid retrieval."""

from __future__ import annotations

import math
from pathlib import Path

from app.config.settings import Settings
from app.database.db import Database
from app.ingestion.indexer import RepositoryIndexer
from app.retrieval.embeddings import HashEmbeddingProvider
from app.retrieval.hybrid import HybridRetriever, reciprocal_rank_fusion
from app.retrieval.vector_store import QdrantVectorStore

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hash_embedding_provider_normalized_and_camel_snake_aware() -> None:
    embedder = HashEmbeddingProvider(dimension=256)
    v1 = embedder.embed_query("verify_api_token authentication")
    v2 = embedder.embed_query("verifyApiToken authentication")
    v3 = embedder.embed_query("kubernetes helm deployment yaml")

    assert embedder.model_id == "hash-embed-256"
    assert len(v1) == 256
    norm = math.sqrt(sum(x * x for x in v1))
    assert math.isclose(norm, 1.0, rel_tol=1e-5)

    assert _cosine(v1, v2) > _cosine(v1, v3)


def test_reciprocal_rank_fusion_formula_and_dedup() -> None:
    list_a = [("c1", 0.9), ("c2", 0.8), ("c1", 0.7)]  # duplicate c1 ignored
    list_b = [("c2", 12.0), ("c3", 5.0), ("c1", 1.0)]

    fused = dict(reciprocal_rank_fusion([list_a, list_b], k=60))
    # c1: 1/61 (list_a rank 1) + 1/63 (list_b rank 3)
    # c2: 1/62 (list_a rank 2) + 1/61 (list_b rank 1)
    # c3: 1/62 (list_b rank 2)
    assert math.isclose(fused["c1"], 1 / 61 + 1 / 63, rel_tol=1e-9)
    assert math.isclose(fused["c2"], 1 / 62 + 1 / 61, rel_tol=1e-9)
    assert math.isclose(fused["c3"], 1 / 62, rel_tol=1e-9)
    assert fused["c2"] > fused["c1"] > fused["c3"]


def test_qdrant_and_hybrid_retrieval_isolation_and_graph_expansion(tmp_path: Path) -> None:
    db = Database(tmp_path / "reposage.db")
    settings = Settings(reposage_embedding_provider="hash", reposage_embedding_dim=256)
    embedder = HashEmbeddingProvider(dimension=256)
    qdrant = QdrantVectorStore(embedder=embedder, path=":memory:")
    indexer = RepositoryIndexer(
        db,
        settings,
        embedding_model=embedder.model_id,
        embedding_dim=embedder.dimension,
        vector_writer=qdrant,
    )

    # Index repo A (demo_repo)
    db.create_repository(
        repo_id="repo_a",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    snap_a = indexer.index_repository("repo_a")

    # Index repo B (separate temp repo with unique marker)
    other_dir = tmp_path / "repo_b"
    other_dir.mkdir()
    (other_dir / "billing.py").write_text(
        "def calculate_invoice_total(items):\n    return sum(items)\n",
        encoding="utf-8",
    )
    db.create_repository(
        repo_id="repo_b",
        name="repo_b",
        source_type="local",
        path_or_url=str(other_dir),
    )
    snap_b = indexer.index_repository("repo_b")

    retriever = HybridRetriever(db=db, vector_store=qdrant)

    # Strict cross-repo isolation on dense search
    hits_a = qdrant.search(
        "calculate_invoice_total",
        repository_id="repo_a",
        commit_sha=snap_a.commit_sha,
        limit=10,
    )
    chunks_a = db.get_chunks_by_ids([cid for cid, _ in hits_a])
    assert all(ch.repository_id == "repo_a" for ch in chunks_a)
    assert all("billing.py" not in ch.file_path for ch in chunks_a)

    # Also test wrong commit_sha returns empty
    empty_sha = qdrant.search(
        "verify_api_token",
        repository_id="repo_a",
        commit_sha="0000000deadbeef",
        limit=10,
    )
    assert empty_sha == []

    # Verify all 4 retrieval modes work strictly scoped to repo_a
    for mode in ("lexical", "dense", "hybrid", "hybrid_graph"):
        results = retriever.retrieve(
            "route_request CloudUnavailableError local fallback tests",
            repository_id="repo_a",
            commit_sha=snap_a.commit_sha,
            snapshot_id=snap_a.id,
            mode=mode,  # type: ignore[arg-type]
            top_k=5,
        )
        assert len(results) >= 1
        assert all(r.chunk.repository_id == "repo_a" for r in results)
        if mode == "hybrid_graph":
            assert any(r.retrieval_source in ("hybrid", "graph_expansion") for r in results)

    # Verify repo_b finds billing.py only
    b_results = retriever.retrieve(
        "calculate_invoice_total",
        repository_id="repo_b",
        commit_sha=snap_b.commit_sha,
        snapshot_id=snap_b.id,
        mode="hybrid",
        top_k=5,
    )
    assert any(r.chunk.file_path == "billing.py" for r in b_results)

    qdrant.close()
    db.close()
