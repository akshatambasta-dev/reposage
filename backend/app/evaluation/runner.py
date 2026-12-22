"""Evaluation runner computing real retrieval, citation, abstention, and latency metrics."""

from __future__ import annotations

import json
import math
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.database.db import Database
from app.graph.workflow import InvestigationRunner
from app.models.schemas import (
    ChatRequest,
    EvalCase,
    EvalRunRequest,
    EvalRunResult,
    ModeMetrics,
    RetrievalMode,
)
from app.retrieval.hybrid import HybridRetriever


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (p / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(ordered[lo], 2)
    frac = idx - lo
    return round(ordered[lo] * (1.0 - frac) + ordered[hi] * frac, 2)


def _normalize_path(path: str) -> str:
    norm = path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def load_dataset(dataset_path: Path) -> list[EvalCase]:
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        items = raw.get("cases", [])
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"Unsupported dataset format in {dataset_path}")
    return [EvalCase.model_validate(item) for item in items]


class EvaluationRunner:
    """Runs evaluation datasets across retrieval modes and records honest measured results."""

    def __init__(
        self,
        *,
        db: Database,
        retriever: HybridRetriever,
        investigation_runner: InvestigationRunner,
        datasets_dir: Path,
        results_dir: Path,
        embedding_model: str,
        llm_provider: str,
    ) -> None:
        self.db = db
        self.retriever = retriever
        self.investigation_runner = investigation_runner
        self.datasets_dir = datasets_dir
        self.results_dir = results_dir
        self.embedding_model = embedding_model
        self.llm_provider = llm_provider

    def list_datasets(self) -> list[str]:
        if not self.datasets_dir.exists():
            return []
        return sorted(p.name for p in self.datasets_dir.glob("*.json"))

    def _resolve_dataset_path(self, dataset_name: str) -> Path:
        safe_name = Path(dataset_name).name
        if safe_name != dataset_name or not safe_name.endswith(".json"):
            raise ValueError(f"Invalid dataset name: {dataset_name!r}")
        path = (self.datasets_dir / safe_name).resolve()
        if not path.exists():
            raise FileNotFoundError(f"Dataset '{safe_name}' not found in {self.datasets_dir}.")
        return path

    def run(self, request: EvalRunRequest, *, write_reports: bool = True) -> EvalRunResult:
        repo = self.db.get_repository(request.repository_id)
        if repo is None:
            raise LookupError(f"Repository '{request.repository_id}' not found.")

        snapshot = self.db.get_latest_snapshot(request.repository_id, only_completed=True)
        if snapshot is None:
            raise LookupError(
                f"No completed snapshot found for repository '{request.repository_id}'."
            )

        dataset_path = self._resolve_dataset_path(request.dataset_name)
        cases = load_dataset(dataset_path)
        mode_metrics: list[ModeMetrics] = []

        for mode in request.modes:
            metrics = self._evaluate_mode(
                mode=mode,
                cases=cases,
                repository_id=request.repository_id,
                snapshot_id=snapshot.id,
                commit_sha=snapshot.commit_sha,
                top_k=request.top_k,
                run_answers=request.run_answers,
            )
            mode_metrics.append(metrics)

        run_id = f"eval_{uuid.uuid4().hex[:12]}"
        result = EvalRunResult(
            run_id=run_id,
            repository_id=request.repository_id,
            commit_sha=snapshot.commit_sha,
            dataset_name=request.dataset_name,
            top_k=request.top_k,
            created_at=datetime.now(UTC).isoformat(),
            embedding_model=self.embedding_model,
            llm_provider=self.llm_provider,
            modes=mode_metrics,
            notes=(
                "Measured offline against the indexed snapshot. "
                f"run_answers={request.run_answers}."
            ),
        )

        self.db.save_evaluation_run(
            run_id=run_id,
            repository_id=request.repository_id,
            commit_sha=snapshot.commit_sha,
            dataset_name=request.dataset_name,
            result=result.model_dump(),
        )

        if write_reports:
            self._write_report_files(result)

        return result

    def _evaluate_mode(
        self,
        *,
        mode: RetrievalMode,
        cases: list[EvalCase],
        repository_id: str,
        snapshot_id: str,
        commit_sha: str,
        top_k: int,
        run_answers: bool,
    ) -> ModeMetrics:
        precisions: list[float] = []
        recalls: list[float] = []
        rr_scores: list[float] = []
        latencies: list[float] = []
        failures: list[dict[str, Any]] = []

        total_citations = 0
        verified_citations = 0
        answerable_cases = 0
        cases_with_verified_citation = 0
        abstention_cases = 0
        abstention_correct = 0

        for case in cases:
            expected_files = {_normalize_path(p) for p in case.expected_files}
            started = time.perf_counter()
            retrieved = self.retriever.retrieve(
                case.question,
                repository_id=repository_id,
                commit_sha=commit_sha,
                snapshot_id=snapshot_id,
                mode=mode,
                top_k=top_k,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0

            if not case.should_abstain and expected_files:
                ranked_files: list[str] = []
                for rc in retrieved:
                    fp = _normalize_path(rc.chunk.file_path)
                    if fp not in ranked_files:
                        ranked_files.append(fp)
                    if len(ranked_files) >= top_k:
                        break

                hits = [fp for fp in ranked_files if fp in expected_files]
                prec = len(hits) / top_k if top_k > 0 else 0.0
                rec = len(hits) / len(expected_files)
                rr = 0.0
                for rank_idx, fp in enumerate(ranked_files, start=1):
                    if fp in expected_files:
                        rr = 1.0 / rank_idx
                        break

                precisions.append(prec)
                recalls.append(rec)
                rr_scores.append(rr)

                if rec < 1.0:
                    failures.append(
                        {
                            "case_id": case.id,
                            "category": case.category,
                            "reason": "missing_expected_file",
                            "expected_files": sorted(expected_files),
                            "retrieved_files": ranked_files,
                        }
                    )

            if run_answers:
                chat_started = time.perf_counter()
                resp = self.investigation_runner.run(
                    ChatRequest(
                        repository_id=repository_id,
                        question=case.question,
                        commit_sha=commit_sha,
                        retrieval_mode=mode,
                        top_k=top_k,
                    )
                )
                elapsed_ms = (time.perf_counter() - chat_started) * 1000.0

                if case.should_abstain:
                    abstention_cases += 1
                    if resp.status == "abstained":
                        abstention_correct += 1
                    else:
                        failures.append(
                            {
                                "case_id": case.id,
                                "category": case.category,
                                "reason": "failed_to_abstain",
                                "status": resp.status,
                            }
                        )
                else:
                    answerable_cases += 1
                    total_citations += len(resp.citations)
                    v_count = sum(1 for c in resp.citations if c.verified)
                    verified_citations += v_count
                    if v_count > 0:
                        cases_with_verified_citation += 1
                    elif resp.status == "abstained":
                        failures.append(
                            {
                                "case_id": case.id,
                                "category": case.category,
                                "reason": "unexpected_abstention",
                                "stop_reason": resp.stop_reason,
                            }
                        )

            latencies.append(elapsed_ms)

        retrieval_count = len(precisions)
        avg_p = round(sum(precisions) / retrieval_count, 4) if retrieval_count else 0.0
        avg_r = round(sum(recalls) / retrieval_count, 4) if retrieval_count else 0.0
        avg_mrr = round(sum(rr_scores) / retrieval_count, 4) if retrieval_count else 0.0

        cit_validity = (
            round(verified_citations / total_citations, 4)
            if run_answers and total_citations > 0
            else (1.0 if run_answers and answerable_cases == 0 else (0.0 if run_answers else None))
        )
        cit_coverage = (
            round(cases_with_verified_citation / answerable_cases, 4)
            if run_answers and answerable_cases > 0
            else None
        )
        abs_acc = (
            round(abstention_correct / abstention_cases, 4)
            if run_answers and abstention_cases > 0
            else None
        )

        return ModeMetrics(
            mode=mode,
            total_cases=len(cases),
            retrieval_cases=retrieval_count,
            precision_at_k=avg_p,
            recall_at_k=avg_r,
            mrr=avg_mrr,
            citation_validity_rate=cit_validity,
            citation_coverage=cit_coverage,
            abstention_accuracy=abs_acc,
            p50_latency_ms=_percentile(latencies, 50),
            p95_latency_ms=_percentile(latencies, 95),
            failures=failures[:25],
        )

    def _write_report_files(self, result: EvalRunResult) -> None:
        self.results_dir.mkdir(parents=True, exist_ok=True)
        json_path = self.results_dir / f"{result.run_id}.json"
        md_path = self.results_dir / f"{result.run_id}.md"

        json_path.write_text(
            json.dumps(result.model_dump(), indent=2),
            encoding="utf-8",
        )

        lines = [
            f"# Evaluation Report — {result.run_id}",
            "",
            f"- Dataset: `{result.dataset_name}`",
            f"- Repository: `{result.repository_id}` @ `{result.commit_sha[:12]}`",
            f"- Embedder: `{result.embedding_model}`",
            f"- LLM Provider: `{result.llm_provider}`",
            f"- Top-k: `{result.top_k}`",
            f"- Created: `{result.created_at}`",
            "",
            "| Mode | Cases | P@k | R@k | MRR | Cit Validity | Cit Coverage | Abstention | p50 ms | p95 ms |",
            "|------|------:|----:|----:|----:|-------------:|-------------:|-----------:|-------:|-------:|",
        ]
        for m in result.modes:
            cv = f"{m.citation_validity_rate:.3f}" if m.citation_validity_rate is not None else "n/a"
            cc = f"{m.citation_coverage:.3f}" if m.citation_coverage is not None else "n/a"
            aa = f"{m.abstention_accuracy:.3f}" if m.abstention_accuracy is not None else "n/a"
            lines.append(
                f"| `{m.mode}` | {m.total_cases} | {m.precision_at_k:.3f} | {m.recall_at_k:.3f} | "
                f"{m.mrr:.3f} | {cv} | {cc} | {aa} | {m.p50_latency_ms:.1f} | {m.p95_latency_ms:.1f} |"
            )
        lines.append("")
        md_path.write_text("\n".join(lines), encoding="utf-8")
