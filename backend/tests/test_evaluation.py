"""Tests for offline evaluation runner metrics, abstention scoring, and report generation."""

from __future__ import annotations

from pathlib import Path

from app.config.settings import Settings
from app.database.db import Database
from app.evaluation.runner import EvaluationRunner
from app.graph.workflow import InvestigationRunner
from app.ingestion.indexer import RepositoryIndexer
from app.llm.provider import MockLLMProvider
from app.models.schemas import EvalRunRequest
from app.retrieval.embeddings import HashEmbeddingProvider
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.vector_store import QdrantVectorStore

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_REPO_PATH = REPO_ROOT / "sample_data" / "demo_repo"
DATASETS_DIR = REPO_ROOT / "evaluation" / "datasets"


def test_evaluation_runner_computes_real_metrics_and_reports(tmp_path: Path) -> None:
    db = Database(tmp_path / "eval.db")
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
    db.create_repository(
        repo_id="repo_demo",
        name="demo_repo",
        source_type="local",
        path_or_url=str(DEMO_REPO_PATH),
    )
    indexer.index_repository("repo_demo")

    retriever = HybridRetriever(db=db, vector_store=qdrant)
    investigation_runner = InvestigationRunner(
        db=db,
        retriever=retriever,
        llm_provider=MockLLMProvider(),
        settings=settings,
    )
    results_dir = tmp_path / "results"
    eval_runner = EvaluationRunner(
        db=db,
        retriever=retriever,
        investigation_runner=investigation_runner,
        datasets_dir=DATASETS_DIR,
        results_dir=results_dir,
        embedding_model=embedder.model_id,
        llm_provider="mock/mock-grounded-v1",
    )

    assert "demo_repo_eval.json" in eval_runner.list_datasets()
    result = eval_runner.run(
        EvalRunRequest(
            repository_id="repo_demo",
            dataset_name="demo_repo_eval.json",
            modes=["lexical", "hybrid_graph"],
            top_k=5,
            run_answers=True,
        ),
        write_reports=True,
    )

    assert len(result.modes) == 2
    for m in result.modes:
        assert m.total_cases == 21
        assert m.retrieval_cases == 18
        assert 0.0 <= m.precision_at_k <= 1.0
        assert 0.0 <= m.recall_at_k <= 1.0
        assert 0.0 <= m.mrr <= 1.0
        assert m.citation_validity_rate is not None and 0.0 <= m.citation_validity_rate <= 1.0
        assert m.abstention_accuracy is not None and m.abstention_accuracy >= 0.66
        assert m.p50_latency_ms >= 0.0
        assert m.p95_latency_ms >= m.p50_latency_ms

    assert (results_dir / f"{result.run_id}.json").exists()
    assert (results_dir / f"{result.run_id}.md").exists()

    qdrant.close()
    db.close()
