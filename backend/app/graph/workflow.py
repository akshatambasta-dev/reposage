"""Bounded LangGraph StateGraph orchestrating RepoSage repository investigations."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.config.settings import Settings
from app.database.db import Database
from app.graph.tools import RepoSageToolkit, ToolCallLimitError
from app.llm.provider import LLMProvider
from app.models.schemas import (
    ChatRequest,
    ChatResponse,
    Citation,
    InvestigationStatus,
    QueryType,
    RetrievalMode,
    RetrievedChunk,
    TraceStep,
)
from app.retrieval.embeddings import tokenize_code_text
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.rag import (
    SYSTEM_INSTRUCTION,
    CitationValidator,
    build_evidence_prompt,
    detect_abstention,
)

logger = logging.getLogger(__name__)

_QUERY_STOP = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "what",
    "where",
    "when",
    "how",
    "why",
    "does",
    "into",
    "about",
    "are",
    "is",
    "in",
    "of",
    "to",
    "on",
    "it",
    "an",
    "a",
    "which",
    "repo",
    "repository",
    "code",
    "file",
    "files",
    "project",
    "use",
    "used",
    "uses",
    "using",
    "can",
    "you",
    "show",
    "explain",
    "find",
    "list",
    "tell",
    "me",
}

_ABSENT_TECH_TERMS = {
    "langgraph",
    "langchain",
    "redis",
    "kubernetes",
    "k8s",
    "django",
    "kafka",
    "elasticsearch",
    "mongodb",
    "graphql",
    "celery",
    "rabbitmq",
    "terraform",
    "spark",
    "airflow",
    "snowflake",
    "stripe",
    "grpc",
}


class RepoSageState(TypedDict, total=False):
    question: str
    repository_id: str
    snapshot_id: str
    commit_sha: str
    retrieval_mode: RetrievalMode
    top_k: int
    max_retries: int
    query_type: QueryType
    search_plan: list[str]
    queries_tried: list[str]
    retrieved_chunks: list[RetrievedChunk]
    related_symbols: list[str]
    relationships_summary: str
    inspected_files: list[str]
    evidence_sufficient: bool
    answer: str
    citations: list[Citation]
    limitations: list[str]
    retry_count: int
    tool_calls_used: int
    stop_reason: str
    status: InvestigationStatus
    model_provider: str
    model_id: str
    token_usage: dict[str, int]
    trace_steps: list[TraceStep]


def classify_query_type(question: str) -> QueryType:
    """Deterministic rule-based classifier covering all 6 investigation categories."""
    q = question.lower()
    if any(w in q for w in ("why ", "bug", "error", "fail", "failing", "crash", "exception", "debug", "broken", "wrong")):
        return "debugging_hypothesis"
    if any(w in q for w in ("impact", "break if", "affect", "depends on", "depend on", "callers of", "who calls", "blast radius", "change ")):
        return "impact_analysis"
    if any(w in q for w in ("flow", "pipeline", "trace", "step by step", "how does", "lifecycle", "request goes", "end to end", "end-to-end", "fallback")):
        return "execution_flow"
    if any(w in q for w in ("doc", "document", "readme", "onboarding", "setup", "install", "how to run", "explain module")):
        return "documentation"
    if any(w in q for w in ("overview", "architecture", "summary", "summarize", "structure", "entry point", "main modules", "what does this repo")):
        return "overview"
    return "code_search"


def _emit_step(
    steps: list[TraceStep],
    on_step: Callable[[TraceStep], None] | None,
    step_name: str,
    node: str,
    summary: str,
    started: float,
    metadata: dict[str, Any] | None = None,
) -> list[TraceStep]:
    trace = TraceStep(
        step=step_name,
        node=node,
        summary=summary,
        duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
        metadata=metadata or {},
    )
    updated = list(steps) + [trace]
    if on_step is not None:
        try:
            on_step(trace)
        except Exception:
            logger.debug("on_step callback failed for node=%s", node, exc_info=True)
    return updated


def build_investigation_graph(
    *,
    toolkit: RepoSageToolkit,
    llm_provider: LLMProvider,
    citation_validator: CitationValidator,
    max_context_chunks: int = 12,
    max_context_chars: int = 24_000,
    llm_timeout_s: float = 45.0,
    on_step: Callable[[TraceStep], None] | None = None,
):
    """Compile a bounded LangGraph StateGraph for a single investigation run."""

    def classify_query(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        q_type = classify_query_type(state["question"])
        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            "1",
            "classify_query",
            f"Classified question as '{q_type}'.",
            started,
            {"query_type": q_type},
        )
        return {"query_type": q_type, "trace_steps": steps}

    def plan_investigation(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        q_type = state.get("query_type", "code_search")
        plan = [f"search_code({state['retrieval_mode']})"]
        if q_type == "overview":
            plan.append("get_repo_structure")
            plan.append("list_imports")
        elif q_type in ("execution_flow", "debugging_hypothesis"):
            plan.append("get_callers/get_callees")
        elif q_type == "impact_analysis":
            plan.append("get_callers/find_references/search_tests")
        elif q_type == "documentation":
            plan.append("get_repo_structure")
        else:
            plan.append("find_references")

        q_low = state["question"].lower()
        if any(w in q_low for w in ("test", "tests", "coverage", "verify")):
            if "search_tests" not in plan:
                plan.append("search_tests")

        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            "2",
            "plan_investigation",
            f"Planned {len(plan)} steps: {', '.join(plan)}.",
            started,
            {"plan": plan},
        )
        return {
            "search_plan": plan,
            "queries_tried": [state["question"]],
            "trace_steps": steps,
        }

    def retrieve_candidates(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        queries_tried = state.get("queries_tried") or [state["question"]]
        active_query = queries_tried[-1]
        existing = list(state.get("retrieved_chunks", []))
        existing_by_id = {rc.chunk.chunk_id: rc for rc in existing}
        new_count = 0

        try:
            hits = toolkit.search_code(
                active_query,
                mode=state["retrieval_mode"],
                top_k=state["top_k"],
            )
            for hit in hits:
                cid = hit.chunk.chunk_id
                if cid not in existing_by_id:
                    existing_by_id[cid] = hit
                    new_count += 1
                elif hit.score > existing_by_id[cid].score:
                    existing_by_id[cid] = hit
        except ToolCallLimitError:
            pass

        merged = sorted(
            existing_by_id.values(),
            key=lambda rc: (0 if rc.retrieval_source != "graph_expansion" else 1, -rc.score),
        )[:max_context_chunks]
        for idx, item in enumerate(merged, start=1):
            item.rank = idx

        inspected = sorted({rc.chunk.file_path for rc in merged})
        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            f"3.{state.get('retry_count', 0)}",
            "retrieve_candidates",
            f"Retrieved {new_count} new chunks ({len(merged)} total) for query attempt {len(queries_tried)}.",
            started,
            {"new_chunks": new_count, "total_chunks": len(merged), "mode": state["retrieval_mode"]},
        )
        return {
            "retrieved_chunks": merged,
            "inspected_files": inspected,
            "tool_calls_used": toolkit.calls_used,
            "trace_steps": steps,
        }

    def expand_context(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        q_type = state.get("query_type", "code_search")
        chunks = state.get("retrieved_chunks", [])
        rel_lines: list[str] = []
        related_symbols: list[str] = []

        # Collect candidate symbols from top retrieved chunks
        seed_symbols: list[str] = []
        for rc in chunks[:3]:
            name = rc.chunk.symbol_name
            if name and rc.chunk.symbol_type not in {"module", "file", "markdown", "doc"}:
                short = name.split(".")[-1]
                if short not in seed_symbols:
                    seed_symbols.append(short)

        try:
            if q_type in ("overview", "documentation"):
                struct = toolkit.get_repo_structure()
                rel_lines.append(
                    f"Repository structure: {struct['total_files']} files, "
                    f"languages={struct['languages']}, entry_points={struct['entry_points']}"
                )
                if chunks:
                    imports = toolkit.list_imports(chunks[0].chunk.file_path)
                    for imp in imports[:10]:
                        rel_lines.append(f"IMPORT {imp.file_path}:{imp.line_number} -> {imp.target_symbol}")

            if q_type in ("execution_flow", "debugging_hypothesis", "impact_analysis", "code_search") and seed_symbols:
                primary = seed_symbols[0]
                callers = toolkit.get_callers(primary)
                for c in callers[:6]:
                    rel_lines.append(f"CALLS {c.source_symbol} ({c.file_path}:{c.line_number}) -> {c.target_symbol}")
                    related_symbols.append(c.source_symbol)

                callees = toolkit.get_callees(primary)
                for c in callees[:6]:
                    rel_lines.append(f"CALLS {c.source_symbol} -> {c.target_symbol} ({c.file_path}:{c.line_number})")
                    related_symbols.append(c.target_symbol)

                if q_type == "impact_analysis":
                    refs = toolkit.find_references(primary)
                    for r in refs[:6]:
                        rel_lines.append(f"{r.type} {r.source_symbol} -> {r.target_symbol} ({r.file_path}:{r.line_number})")

            q_low = state["question"].lower()
            if q_type == "impact_analysis" or any(w in q_low for w in ("test", "tests", "verify", "coverage")):
                term = seed_symbols[0] if seed_symbols else (tokenize_code_text(state["question"]) or ["test"])[0]
                tests = toolkit.search_tests(term)
                for t in tests[:6]:
                    rel_lines.append(f"TESTS {t.source_symbol} ({t.file_path}:{t.line_number}) -> {t.target_symbol}")
                    related_symbols.append(t.source_symbol)
        except ToolCallLimitError:
            rel_lines.append("Note: stopped graph expansion early at bounded tool-call limit.")

        summary_text = "\n".join(dict.fromkeys(rel_lines))[:2800]
        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            f"4.{state.get('retry_count', 0)}",
            "expand_context",
            f"Expanded code graph context ({len(rel_lines)} relationship facts, {toolkit.calls_used}/{toolkit.max_tool_calls} tool calls).",
            started,
            {"relationship_count": len(rel_lines), "tool_calls_used": toolkit.calls_used},
        )
        return {
            "related_symbols": sorted(set(related_symbols))[:20],
            "relationships_summary": summary_text,
            "tool_calls_used": toolkit.calls_used,
            "trace_steps": steps,
        }

    def validate_evidence(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        chunks = state.get("retrieved_chunks", [])
        question = state["question"]
        q_tokens = [t for t in tokenize_code_text(question) if t not in _QUERY_STOP]

        combined_corpus = " ".join(
            f"{rc.chunk.file_path} {rc.chunk.symbol_name} {rc.chunk.content}"
            for rc in chunks
        )
        if state.get("relationships_summary"):
            combined_corpus += " " + state["relationships_summary"]
        corpus_tokens = set(tokenize_code_text(combined_corpus))

        overlap = [t for t in q_tokens if t in corpus_tokens]
        absent_tech = [t for t in q_tokens if t in _ABSENT_TECH_TERMS and t not in corpus_tokens]

        sufficient = False
        reason = "no_chunks"
        if not chunks:
            sufficient = False
            reason = "no_chunks_retrieved"
        elif absent_tech:
            sufficient = False
            reason = f"absent_entity:{','.join(sorted(set(absent_tech)))}"
        elif state.get("query_type") == "overview" and len(chunks) >= 1:
            sufficient = True
            reason = "sufficient_overview_evidence"
        elif q_tokens and len(overlap) == 0:
            sufficient = False
            reason = "zero_token_overlap"
        elif q_tokens and (len(overlap) / len(set(q_tokens))) < 0.25 and len(overlap) < 2:
            sufficient = False
            reason = "weak_token_overlap"
        else:
            sufficient = True
            reason = "sufficient_evidence"

        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            f"5.{state.get('retry_count', 0)}",
            "validate_evidence",
            f"Evidence sufficient={sufficient} ({reason}; overlap={len(overlap)}/{len(set(q_tokens))}).",
            started,
            {"sufficient": sufficient, "reason": reason, "overlap": len(overlap)},
        )
        return {
            "evidence_sufficient": sufficient,
            "stop_reason": reason,
            "trace_steps": steps,
        }

    def route_after_validation(state: RepoSageState) -> str:
        if state.get("evidence_sufficient"):
            return "generate_answer"
        retry_count = int(state.get("retry_count", 0))
        max_retries = int(state.get("max_retries", 2))
        stop_reason = state.get("stop_reason", "")
        # If the user asked for a clearly absent external technology and we already retrieved once,
        # avoid pointless retries beyond 1 check.
        if stop_reason.startswith("absent_entity:") and retry_count >= 1:
            return "return_answer_or_abstain"
        if retry_count < max_retries and toolkit.calls_used < toolkit.max_tool_calls:
            return "refine_query"
        return "return_answer_or_abstain"

    def refine_query(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        retry_count = int(state.get("retry_count", 0)) + 1
        tried = list(state.get("queries_tried", []))
        base_tokens = [t for t in tokenize_code_text(state["question"]) if t not in _QUERY_STOP]

        # Add symbols discovered from previous chunks or alternate keywords
        extra_terms: list[str] = []
        for sym in state.get("related_symbols", [])[:3]:
            short = sym.split(".")[-1]
            if short.lower() not in base_tokens:
                extra_terms.append(short)
        for t in ("handler", "router", "config", "auth", "fallback", "safety"):
            if t in state["question"].lower() and t not in base_tokens:
                extra_terms.append(t)

        refined_parts = list(dict.fromkeys(base_tokens + extra_terms))
        refined = " ".join(refined_parts) if refined_parts else state["question"]
        if refined in tried:
            refined = f"{refined} implementation module definition"
        tried.append(refined)

        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            f"6.{retry_count}",
            "refine_query",
            f"Refining query (retry {retry_count}/{state.get('max_retries', 2)}): {refined!r}.",
            started,
            {"retry_count": retry_count, "refined_query": refined},
        )
        return {
            "retry_count": retry_count,
            "queries_tried": tried,
            "trace_steps": steps,
        }

    def generate_answer(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        prompt = build_evidence_prompt(
            question=state["question"],
            query_type=state.get("query_type", "code_search"),
            chunks=state.get("retrieved_chunks", []),
            max_chars=max_context_chars,
            relationships_summary=state.get("relationships_summary", ""),
        )
        result = llm_provider.generate(
            SYSTEM_INSTRUCTION,
            prompt,
            temperature=0.1,
            timeout_s=llm_timeout_s,
        )
        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            "7",
            "generate_answer",
            f"Generated response using {result.provider}/{result.model_id} ({len(result.text)} chars).",
            started,
            {
                "provider": result.provider,
                "model_id": result.model_id,
                "token_usage": result.token_usage,
            },
        )
        return {
            "answer": result.text,
            "model_provider": result.provider,
            "model_id": result.model_id,
            "token_usage": result.token_usage,
            "trace_steps": steps,
        }

    def validate_citations(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        answer = state.get("answer", "")
        limitations = list(state.get("limitations", []))
        citations = citation_validator.validate(
            answer,
            repository_id=state["repository_id"],
            snapshot_id=state["snapshot_id"],
            commit_sha=state["commit_sha"],
            retrieved_chunks=state.get("retrieved_chunks", []),
        )
        unverified = [c for c in citations if not c.verified]
        verified_count = len(citations) - len(unverified)
        if unverified:
            bad = ", ".join(f"{c.file_path}:{c.start_line}-{c.end_line}" for c in unverified[:5])
            limitations.append(
                f"{len(unverified)} citation(s) could not be verified against the indexed snapshot: {bad}."
            )

        status: InvestigationStatus = "ok"
        if detect_abstention(answer):
            status = "abstained"
        elif unverified:
            status = "partial"
        elif not citations:
            limitations.append("Response did not include verifiable inline [path:start-end] citations.")
            status = "partial"

        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            "8",
            "validate_citations",
            f"Validated {len(citations)} citations ({verified_count} verified, {len(unverified)} unverified).",
            started,
            {"verified": verified_count, "unverified": len(unverified), "status": status},
        )
        return {
            "citations": citations,
            "limitations": limitations,
            "status": status,
            "trace_steps": steps,
        }

    def return_answer_or_abstain(state: RepoSageState) -> dict[str, Any]:
        started = time.perf_counter()
        answer = state.get("answer", "")
        limitations = list(state.get("limitations", []))
        status = state.get("status", "ok")
        stop_reason = state.get("stop_reason", "sufficient_evidence")

        if not state.get("evidence_sufficient") or not answer.strip():
            status = "abstained"
            retry_count = int(state.get("retry_count", 0))
            if stop_reason.startswith("absent_entity:"):
                missing = stop_reason.split(":", 1)[1]
                answer = (
                    f"ABSTAIN: INSUFFICIENT_EVIDENCE: The indexed repository snapshot "
                    f"({state['commit_sha'][:12]}) contains no evidence of `{missing}`."
                )
            else:
                answer = (
                    "ABSTAIN: INSUFFICIENT_EVIDENCE: After searching the indexed repository "
                    f"snapshot ({state['commit_sha'][:12]}) across {retry_count + 1} attempt(s), "
                    "no sufficiently relevant source evidence was found to answer safely."
                )
            limitations.append(f"Stopped with reason: {stop_reason}.")
            if not state.get("model_provider"):
                provider_name = llm_provider.provider_name
                model_id = llm_provider.model_id
            else:
                provider_name = state["model_provider"]
                model_id = state.get("model_id", llm_provider.model_id)
        else:
            provider_name = state.get("model_provider", llm_provider.provider_name)
            model_id = state.get("model_id", llm_provider.model_id)

        steps = _emit_step(
            state.get("trace_steps", []),
            on_step,
            "9",
            "return_answer_or_abstain",
            f"Finalized investigation with status='{status}' and stop_reason='{stop_reason}'.",
            started,
            {"status": status, "stop_reason": stop_reason},
        )
        return {
            "answer": answer,
            "status": status,
            "limitations": limitations,
            "model_provider": provider_name,
            "model_id": model_id,
            "trace_steps": steps,
        }

    graph = StateGraph(RepoSageState)
    graph.add_node("classify_query", classify_query)
    graph.add_node("plan_investigation", plan_investigation)
    graph.add_node("retrieve_candidates", retrieve_candidates)
    graph.add_node("expand_context", expand_context)
    graph.add_node("validate_evidence", validate_evidence)
    graph.add_node("refine_query", refine_query)
    graph.add_node("generate_answer", generate_answer)
    graph.add_node("validate_citations", validate_citations)
    graph.add_node("return_answer_or_abstain", return_answer_or_abstain)

    graph.add_edge(START, "classify_query")
    graph.add_edge("classify_query", "plan_investigation")
    graph.add_edge("plan_investigation", "retrieve_candidates")
    graph.add_edge("retrieve_candidates", "expand_context")
    graph.add_edge("expand_context", "validate_evidence")
    graph.add_conditional_edges(
        "validate_evidence",
        route_after_validation,
        {
            "generate_answer": "generate_answer",
            "refine_query": "refine_query",
            "return_answer_or_abstain": "return_answer_or_abstain",
        },
    )
    graph.add_edge("refine_query", "retrieve_candidates")
    graph.add_edge("generate_answer", "validate_citations")
    graph.add_edge("validate_citations", "return_answer_or_abstain")
    graph.add_edge("return_answer_or_abstain", END)

    return graph.compile()


class InvestigationRunner:
    """High-level entry point executing and persisting bounded LangGraph investigations."""

    def __init__(
        self,
        *,
        db: Database,
        retriever: HybridRetriever,
        llm_provider: LLMProvider,
        settings: Settings,
    ) -> None:
        self.db = db
        self.retriever = retriever
        self.llm_provider = llm_provider
        self.settings = settings
        self.citation_validator = CitationValidator(db)

    def run(
        self,
        request: ChatRequest,
        *,
        on_step: Callable[[TraceStep], None] | None = None,
    ) -> ChatResponse:
        started = time.perf_counter()
        repo = self.db.get_repository(request.repository_id)
        if repo is None:
            raise LookupError(f"Repository '{request.repository_id}' not found.")

        if request.commit_sha:
            snapshot = self.db.get_snapshot_by_sha(request.repository_id, request.commit_sha)
        else:
            snapshot = self.db.get_latest_snapshot(request.repository_id, only_completed=True)

        if snapshot is None:
            raise LookupError(
                f"No indexed snapshot found for repository '{request.repository_id}'."
            )

        max_retries = (
            request.max_retries
            if request.max_retries is not None
            else self.settings.reposage_max_retries
        )
        max_retries = max(0, min(max_retries, 5))

        toolkit = RepoSageToolkit(
            db=self.db,
            retriever=self.retriever,
            repository_id=request.repository_id,
            snapshot_id=snapshot.id,
            commit_sha=snapshot.commit_sha,
            max_tool_calls=self.settings.reposage_max_tool_calls,
        )

        compiled = build_investigation_graph(
            toolkit=toolkit,
            llm_provider=self.llm_provider,
            citation_validator=self.citation_validator,
            max_context_chunks=self.settings.reposage_max_context_chunks,
            max_context_chars=self.settings.reposage_max_context_chars,
            llm_timeout_s=self.settings.reposage_llm_timeout_seconds,
            on_step=on_step,
        )

        initial_state: RepoSageState = {
            "question": request.question.strip(),
            "repository_id": request.repository_id,
            "snapshot_id": snapshot.id,
            "commit_sha": snapshot.commit_sha,
            "retrieval_mode": request.retrieval_mode,
            "top_k": request.top_k,
            "max_retries": max_retries,
            "retry_count": 0,
            "tool_calls_used": 0,
            "retrieved_chunks": [],
            "related_symbols": [],
            "relationships_summary": "",
            "inspected_files": [],
            "citations": [],
            "limitations": [],
            "token_usage": {},
            "trace_steps": [],
            "status": "ok",
            "stop_reason": "sufficient_evidence",
        }

        final_state = compiled.invoke(
            initial_state,
            config={"recursion_limit": 25},
        )

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        trace_id = f"trc_{uuid.uuid4().hex[:16]}"
        citations: list[Citation] = final_state.get("citations", [])
        trace_steps: list[TraceStep] = final_state.get("trace_steps", [])
        retrieved_chunks: list[RetrievedChunk] = final_state.get("retrieved_chunks", [])

        response = ChatResponse(
            trace_id=trace_id,
            repository_id=request.repository_id,
            commit_sha=snapshot.commit_sha,
            query_type=final_state.get("query_type", "code_search"),
            status=final_state.get("status", "ok"),
            answer=final_state.get("answer", ""),
            citations=citations,
            limitations=final_state.get("limitations", []),
            retry_count=int(final_state.get("retry_count", 0)),
            stop_reason=final_state.get("stop_reason", "sufficient_evidence"),
            model_provider=final_state.get("model_provider", self.llm_provider.provider_name),
            model_id=final_state.get("model_id", self.llm_provider.model_id),
            retrieval_mode=request.retrieval_mode,
            token_usage=final_state.get("token_usage", {}),
            latency_ms=latency_ms,
            trace_steps=trace_steps,
        )

        cited_chunk_ids = {c.chunk_id for c in citations if c.verified and c.chunk_id}
        evidence_rows = [
            {
                "chunk_id": rc.chunk.chunk_id,
                "file_path": rc.chunk.file_path,
                "start_line": rc.chunk.start_line,
                "end_line": rc.chunk.end_line,
                "relevance_score": rc.score,
                "validation_status": "cited_verified"
                if rc.chunk.chunk_id in cited_chunk_ids
                else "retrieved",
            }
            for rc in retrieved_chunks
        ]

        self.db.save_investigation(
            {
                "trace_id": response.trace_id,
                "repository_id": response.repository_id,
                "commit_sha": response.commit_sha,
                "question": request.question.strip(),
                "query_type": response.query_type,
                "status": response.status,
                "answer": response.answer,
                "citations": [c.model_dump() for c in response.citations],
                "limitations": response.limitations,
                "trace_steps": [t.model_dump() for t in response.trace_steps],
                "retry_count": response.retry_count,
                "stop_reason": response.stop_reason,
                "model_provider": response.model_provider,
                "model_id": response.model_id,
                "retrieval_mode": response.retrieval_mode,
                "token_usage": response.token_usage,
                "latency_ms": response.latency_ms,
                "evidence": evidence_rows,
            }
        )
        return response
