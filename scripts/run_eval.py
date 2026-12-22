#!/usr/bin/env python3
"""CLI benchmark runner for RepoSage retrieval and answer-quality ablations.

Usage (from backend/):
    uv run python ../scripts/run_eval.py
    uv run python ../scripts/run_eval.py --use-real-models --top-k 5
    uv run python ../scripts/run_eval.py --no-answers --modes lexical dense hybrid hybrid_graph
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config.settings import Settings  # noqa: E402
from app.database.db import Database  # noqa: E402
from app.evaluation.runner import EvaluationRunner  # noqa: E402
from app.graph.workflow import InvestigationRunner  # noqa: E402
from app.ingestion.indexer import RepositoryIndexer  # noqa: E402
from app.llm.provider import MockLLMProvider, create_llm_provider  # noqa: E402
from app.models.schemas import EvalRunRequest, EvalRunResult, RetrievalMode  # noqa: E402
from app.retrieval.embeddings import (  # noqa: E402
    HashEmbeddingProvider,
    create_embedding_provider,
)
from app.retrieval.hybrid import HybridRetriever  # noqa: E402
from app.retrieval.vector_store import QdrantVectorStore  # noqa: E402

ALL_MODES: tuple[RetrievalMode, ...] = ("lexical", "dense", "hybrid", "hybrid_graph")


def _fmt_opt(value: float | None, as_percent: bool = False) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%" if as_percent else f"{value:.3f}"


def _format_summary_table(result: EvalRunResult) -> str:
    header = (
        f"{'Mode':<14} {'Cases':>5} {'P@k':>7} {'R@k':>7} {'MRR':>7} "
        f"{'CitVal':>8} {'CitCov':>8} {'Abstain':>8} {'p50 ms':>8} {'p95 ms':>8}"
    )
    sep = "-" * len(header)
    rows = [header, sep]
    for m in result.modes:
        rows.append(
            f"{m.mode:<14} {m.total_cases:>5} "
            f"{m.precision_at_k:>7.3f} {m.recall_at_k:>7.3f} {m.mrr:>7.3f} "
            f"{_fmt_opt(m.citation_validity_rate, True):>8} "
            f"{_fmt_opt(m.citation_coverage, True):>8} "
            f"{_fmt_opt(m.abstention_accuracy, True):>8} "
            f"{m.p50_latency_ms:>8.1f} {m.p95_latency_ms:>8.1f}"
        )
    return "\n".join(rows)


def _format_markdown_report(result: EvalRunResult, repo_path: Path) -> str:
    lines = [
        "# RepoSage Demo Repository Benchmark",
        "",
        f"- **Run ID**: `{result.run_id}`",
        f"- **Repository**: `{repo_path.name}` @ `{result.commit_sha[:12]}`",
        f"- **Dataset**: `{result.dataset_name}`",
        f"- **Embedder**: `{result.embedding_model}`",
        f"- **LLM Provider**: `{result.llm_provider}`",
        f"- **Top-k**: `{result.top_k}`",
        f"- **Created At**: `{result.created_at}`",
        "",
        "| Mode | Cases | P@k | R@k | MRR | Citation Validity | Citation Coverage | Abstention Acc | p50 ms | p95 ms |",
        "|------|------:|----:|----:|----:|------------------:|------------------:|---------------:|-------:|-------:|",
    ]
    for m in result.modes:
        lines.append(
            f"| `{m.mode}` | {m.total_cases} | {m.precision_at_k:.3f} | {m.recall_at_k:.3f} | "
            f"{m.mrr:.3f} | {_fmt_opt(m.citation_validity_rate, True)} | "
            f"{_fmt_opt(m.citation_coverage, True)} | {_fmt_opt(m.abstention_accuracy, True)} | "
            f"{m.p50_latency_ms:.1f} | {m.p95_latency_ms:.1f} |"
        )

    failures_any = any(m.failures for m in result.modes)
    if failures_any:
        lines.extend(["", "## Failures", ""])
        for m in result.modes:
            if not m.failures:
                continue
            lines.append(f"### `{m.mode}` ({len(m.failures)})")
            for f in m.failures:
                cid = f.get("case_id", "unknown")
                reason = f.get("reason", "mismatch")
                expected = f.get("expected_files")
                retrieved = f.get("retrieved_files")
                extra = ""
                if expected is not None or retrieved is not None:
                    extra = f" (expected={expected}, retrieved={retrieved})"
                lines.append(f"- `{cid}`: {reason}{extra}")
            lines.append("")

    if result.notes:
        lines.extend(["", f"> {result.notes}", ""])

    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Index sample_data/demo_repo in isolation and benchmark retrieval modes."
    )
    parser.add_argument(
        "--repo-path",
        type=Path,
        default=REPO_ROOT / "sample_data" / "demo_repo",
        help="Path to the target repository (default: sample_data/demo_repo).",
    )
    parser.add_argument(
        "--dataset",
        type=str,
        default="demo_repo_eval.json",
        help="Dataset filename under evaluation/datasets/ (default: demo_repo_eval.json).",
    )
    parser.add_argument(
        "--modes",
        nargs="+",
        choices=ALL_MODES,
        default=list(ALL_MODES),
        help="Retrieval modes to evaluate.",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Number of chunks to retrieve per query (default: 5).",
    )
    parser.add_argument(
        "--no-answers",
        action="store_true",
        help="Skip full investigation answer generation and benchmark retrieval only.",
    )
    parser.add_argument(
        "--use-real-models",
        action="store_true",
        help="Use configured SentenceTransformers/Gemini providers instead of offline Hash + Mock.",
    )
    parser.add_argument(
        "--output-prefix",
        type=str,
        default="demo_repo_benchmark",
        help="Output filename stem inside evaluation/results/ (default: demo_repo_benchmark).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    repo_path = args.repo_path.resolve()
    datasets_dir = REPO_ROOT / "evaluation" / "datasets"
    results_dir = REPO_ROOT / "evaluation" / "results"

    if not repo_path.exists() or not repo_path.is_dir():
        print(f"Error: repository directory not found: {repo_path}", file=sys.stderr)
        return 1

    dataset_path = datasets_dir / args.dataset
    if not dataset_path.exists():
        print(f"Error: evaluation dataset not found: {dataset_path}", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="reposage_eval_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        db_path = tmp_path / "eval.db"

        if args.use_real_models:
            settings = Settings(
                reposage_data_dir=tmp_path,
                reposage_db_path=db_path,
                reposage_qdrant_path=":memory:",
            )
            embedder = create_embedding_provider(settings)
            llm = create_llm_provider(settings)
        else:
            settings = Settings(
                reposage_data_dir=tmp_path,
                reposage_db_path=db_path,
                reposage_qdrant_path=":memory:",
                reposage_llm_provider="mock",
                reposage_embedding_provider="hash",
            )
            embedder = HashEmbeddingProvider(dimension=settings.reposage_embedding_dim)
            llm = MockLLMProvider()

        db = Database(db_path)
        vector_store = QdrantVectorStore(embedder=embedder, path=":memory:")

        try:
            indexer = RepositoryIndexer(
                db,
                settings,
                embedding_model=embedder.model_id,
                embedding_dim=embedder.dimension,
                vector_writer=vector_store,
            )

            repo = db.create_repository(
                repo_id="repo_demo_eval",
                name=repo_path.name,
                source_type="local",
                path_or_url=str(repo_path),
                access_scope="private_local",
            )
            print(f"Indexing {repo_path} ...")
            snapshot = indexer.index_repository(repo.id, force_full=True)
            print(
                f"Indexed snapshot {snapshot.commit_sha[:8]} "
                f"(files={snapshot.file_count}, symbols={snapshot.symbol_count}, "
                f"chunks={snapshot.chunk_count}, edges={snapshot.relationship_count})"
            )

            retriever = HybridRetriever(db=db, vector_store=vector_store)
            investigation_runner = InvestigationRunner(
                db=db,
                retriever=retriever,
                llm_provider=llm,
                settings=settings,
            )
            eval_runner = EvaluationRunner(
                db=db,
                retriever=retriever,
                investigation_runner=investigation_runner,
                datasets_dir=datasets_dir,
                results_dir=results_dir,
                embedding_model=embedder.model_id,
                llm_provider=f"{llm.provider_name}/{llm.model_id}",
            )

            print(
                f"Running benchmark on {args.dataset} "
                f"(modes={', '.join(args.modes)}, top_k={args.top_k}, "
                f"run_answers={not args.no_answers}) ..."
            )
            result = eval_runner.run(
                EvalRunRequest(
                    repository_id=repo.id,
                    dataset_name=args.dataset,
                    modes=list(args.modes),
                    top_k=args.top_k,
                    run_answers=not args.no_answers,
                ),
                write_reports=False,
            )

            results_dir.mkdir(parents=True, exist_ok=True)
            json_out = results_dir / f"{args.output_prefix}.json"
            md_out = results_dir / f"{args.output_prefix}.md"
            json_out.write_text(
                json.dumps(result.model_dump(), indent=2),
                encoding="utf-8",
            )
            md_out.write_text(
                _format_markdown_report(result, repo_path),
                encoding="utf-8",
            )

            print("")
            print(_format_summary_table(result))
            print("")
            print(f"Saved JSON report: {json_out}")
            print(f"Saved Markdown report: {md_out}")
            return 0
        finally:
            vector_store.close()
            db.close()


if __name__ == "__main__":
    raise SystemExit(main())
