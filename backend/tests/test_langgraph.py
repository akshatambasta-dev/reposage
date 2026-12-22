"""Tests for bounded LangGraph investigation workflow, query classification, and persistence."""

from __future__ import annotations

from pathlib import Path

from app.config.settings import Settings
from app.database.db import Database
from app.graph.workflow import InvestigationRunner, classify_query_type
from app.ingestion.indexer import RepositoryIndexer
from app.llm.provider import MockLLMProvider
from app.models.schemas import ChatRequest
from app.retrieval.embeddings import HashEmbeddingProvider
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.vector_store import QdrantVectorStore

DEMO_REPO_PATH = Path(__file__).resolve().parents[2] / "sample_data" / "demo_repo"


def _setup_runner(tmp_path: Path, max_retries: int = 2, max_tool_calls: int = 6):
    db = Database(tmp_path / "graph.db")
    settings = Settings(
        reposage_embedding_provider="hash",
        reposage_embedding_dim=256,
        reposage_max_retries=max_retries,
        reposage_max_tool_calls=max_tool_calls,
    )
    embedder = HashEmbeddingProvider(dimension=256)
    qdrant = QdrantVectorStore(embedder=embedder, path=":memory:")
    indexer = RepositoryIndexer(
        db,
        settings,
        embedding_model=embedder.model_id,
        embedding_dim=embedder.dimension,
        vector_writer=qdrant,
    )
    db.create_repository(
        repo_id="repo_demo",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    snap = indexer.index_repository("repo_demo")
    retriever = HybridRetriever(db=db, vector_store=qdrant)
    runner = InvestigationRunner(
        db=db,
        retriever=retriever,
        llm_provider=MockLLMProvider(),
        settings=settings,
    )
    return db, qdrant, snap, runner


def test_classify_query_type_covers_all_categories() -> None:
    assert classify_query_type("Give me an overview of the architecture") == "overview"
    assert classify_query_type("Where is verify_api_token defined?") == "code_search"
    assert classify_query_type("How does route_request fallback flow work?") == "execution_flow"
    assert classify_query_type("Why does authentication fail with empty header?") == "debugging_hypothesis"
    assert classify_query_type("What is the impact if we change AppConfig?") == "impact_analysis"
    assert classify_query_type("Summarize the README setup instructions") == "documentation"


def test_langgraph_workflow_answers_with_verified_citations_and_persists_trace(
    tmp_path: Path,
) -> None:
    db, qdrant, snap, runner = _setup_runner(tmp_path)
    seen_nodes: list[str] = []

    response = runner.run(
        ChatRequest(
            repository_id="repo_demo",
            question="How does route_request fall back to local inference on CloudUnavailableError?",
            retrieval_mode="hybrid_graph",
            top_k=5,
        ),
        on_step=lambda step: seen_nodes.append(step.node),
    )

    assert response.status == "ok"
    assert response.commit_sha == snap.commit_sha
    assert any(c.verified for c in response.citations)
    assert "classify_query" in seen_nodes
    assert "retrieve_candidates" in seen_nodes
    assert "validate_citations" in seen_nodes
    assert "return_answer_or_abstain" in seen_nodes

    persisted = db.get_investigation(response.trace_id)
    assert persisted is not None
    assert persisted["trace_id"] == response.trace_id
    assert len(persisted["trace_steps"]) == len(response.trace_steps)

    qdrant.close()
    db.close()


def test_langgraph_workflow_bounds_retries_and_abstains_on_absent_tech(tmp_path: Path) -> None:
    db, qdrant, _snap, runner = _setup_runner(tmp_path, max_retries=2)

    response = runner.run(
        ChatRequest(
            repository_id="repo_demo",
            question="How does this repository configure Kubernetes Redis caching?",
            retrieval_mode="hybrid_graph",
            top_k=4,
            max_retries=2,
        )
    )

    assert response.status == "abstained"
    assert response.retry_count <= 2
    assert "INSUFFICIENT_EVIDENCE" in response.answer

    qdrant.close()
    db.close()
