"""Core Pydantic v2 domain entities and API request/response contracts."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["local", "github"]
IndexingStatus = Literal["queued", "running", "completed", "partial", "failed"]
RelationshipType = Literal[
    "DEFINES",
    "IMPORTS",
    "CALLS",
    "REFERENCES",
    "TESTS",
    "ROUTE_HANDLES",
]
ExtractionMethod = Literal["tree_sitter_ast", "heuristic_static"]
QueryType = Literal[
    "overview",
    "code_search",
    "execution_flow",
    "debugging_hypothesis",
    "impact_analysis",
    "documentation",
]
RetrievalMode = Literal["lexical", "dense", "hybrid", "hybrid_graph"]
InvestigationStatus = Literal["ok", "partial", "abstained", "error"]


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


class HealthOut(BaseModel):
    status: Literal["ok", "degraded"] = "ok"
    app_name: str
    version: str
    database: str
    vector_store: str
    llm_provider: str
    llm_model: str
    gemini_key_configured: bool
    embedding_provider: str
    embedding_model: str
    public_mode: bool = False
    byok_supported: bool = True
    vector_store_mode: str = "local"
    timestamp: datetime


# ---------------------------------------------------------------------------
# Repositories & Snapshots
# ---------------------------------------------------------------------------


class RepositoryCreate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    source_type: SourceType = "local"
    path_or_url: str = Field(min_length=1, max_length=1024)
    default_branch: str | None = Field(default=None, max_length=120)
    access_scope: Literal["private_local", "public_github", "scoped_github"] = "private_local"


class SnapshotOut(BaseModel):
    id: str
    repository_id: str
    commit_sha: str
    indexed_at: str
    parser_version: str
    embedding_model: str
    embedding_dim: int
    index_schema_version: str
    status: IndexingStatus
    file_count: int = 0
    chunk_count: int = 0
    symbol_count: int = 0
    relationship_count: int = 0
    skipped_count: int = 0
    error_message: str | None = None
    manifest_json: str | None = None


class RepositoryOut(BaseModel):
    id: str
    name: str
    source_type: SourceType
    path_or_url: str
    default_branch: str | None = None
    access_scope: str
    created_at: str
    latest_snapshot: SnapshotOut | None = None


class IndexRequest(BaseModel):
    force_full: bool = False
    ref: str | None = None
    background: bool = False


class IndexStatusOut(BaseModel):
    repository_id: str
    status: IndexingStatus | Literal["not_indexed"]
    latest_snapshot: SnapshotOut | None = None
    languages: dict[str, int] = Field(default_factory=dict)


class TreeNode(BaseModel):
    name: str
    path: str
    node_type: Literal["dir", "file"]
    file_id: str | None = None
    language: str | None = None
    size_bytes: int | None = None
    children: list[TreeNode] = Field(default_factory=list)


class RepoStructureOut(BaseModel):
    repository_id: str
    commit_sha: str
    total_files: int
    languages: dict[str, int]
    entry_points: list[str] = Field(default_factory=list)
    tree: list[TreeNode] = Field(default_factory=list)


class GraphSymbolBrief(BaseModel):
    name: str
    qualified_name: str
    symbol_type: str
    start_line: int
    end_line: int
    signature: str = ""


class GraphNodeOut(BaseModel):
    id: str
    label: str
    kind: Literal["repo", "dir", "file", "route"]
    path: str = ""
    file_id: str | None = None
    parent_id: str | None = None
    language: str = ""
    line_count: int = 0
    size_bytes: int = 0
    is_entry_point: bool = False
    symbol_count: int = 0
    symbols: list[GraphSymbolBrief] = Field(default_factory=list)
    in_degree: int = 0
    out_degree: int = 0


class GraphEdgeOut(BaseModel):
    id: str
    source: str
    target: str
    type: Literal["CONTAINS", "IMPORTS", "CALLS", "REFERENCES", "TESTS", "ROUTE_HANDLES"]
    source_symbol: str = ""
    target_symbol: str = ""
    line_number: int = 0
    confidence: float = 1.0
    extraction_method: str = "tree_sitter_ast"


class RepoGraphOut(BaseModel):
    repository_id: str
    repository_name: str
    commit_sha: str
    total_nodes: int
    total_edges: int
    languages: dict[str, int] = Field(default_factory=dict)
    nodes: list[GraphNodeOut] = Field(default_factory=list)
    edges: list[GraphEdgeOut] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsed Entities (Files, Symbols, Chunks, Relationships)
# ---------------------------------------------------------------------------


class FileRecordOut(BaseModel):
    id: str
    snapshot_id: str
    path: str
    language: str
    size_bytes: int
    sha256: str
    indexing_status: str
    line_count: int = 0


class FileContentOut(BaseModel):
    file_id: str
    repository_id: str
    snapshot_id: str
    commit_sha: str
    path: str
    language: str
    line_count: int
    content: str
    numbered_lines: list[dict[str, Any]] = Field(default_factory=list)


class SymbolOut(BaseModel):
    symbol_id: str
    snapshot_id: str
    file_path: str
    name: str
    qualified_name: str
    symbol_type: str
    language: str
    start_line: int
    end_line: int
    signature: str = ""
    docstring: str = ""


class CodeChunkOut(BaseModel):
    chunk_id: str
    snapshot_id: str
    repository_id: str
    commit_sha: str
    file_path: str
    symbol_id: str | None = None
    symbol_name: str
    symbol_type: str
    language: str
    start_line: int
    end_line: int
    content_hash: str
    content: str
    vector_id: str | None = None


class RelationshipOut(BaseModel):
    id: str | None = None
    snapshot_id: str
    source_symbol: str
    target_symbol: str
    type: RelationshipType
    file_path: str
    line_number: int
    extraction_method: ExtractionMethod = "tree_sitter_ast"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Retrieval, Citations & Chat Investigation
# ---------------------------------------------------------------------------


class RetrievedChunk(BaseModel):
    chunk: CodeChunkOut
    score: float
    retrieval_source: str  # lexical | dense | hybrid | graph_expansion
    rank: int | None = None


class Citation(BaseModel):
    repository_id: str
    commit_sha: str
    file_path: str
    start_line: int
    end_line: int
    symbol: str = ""
    chunk_id: str = ""
    verified: bool = False
    claim_support: float | None = None
    validation_note: str = ""


class TraceStep(BaseModel):
    step: str
    node: str
    summary: str
    duration_ms: float = 0.0
    metadata: dict[str, Any] = Field(default_factory=dict)


class ChatRequest(BaseModel):
    repository_id: str = Field(min_length=1)
    question: str = Field(min_length=2, max_length=2000)
    commit_sha: str | None = None
    retrieval_mode: RetrievalMode = "hybrid_graph"
    top_k: int = Field(default=6, ge=1, le=20)
    max_retries: int | None = Field(default=None, ge=0, le=5)


class ChatResponse(BaseModel):
    trace_id: str
    repository_id: str
    commit_sha: str
    query_type: QueryType
    status: InvestigationStatus
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    retry_count: int = 0
    stop_reason: str = "sufficient_evidence"
    model_provider: str = ""
    model_id: str = ""
    retrieval_mode: RetrievalMode = "hybrid_graph"
    token_usage: dict[str, int] = Field(default_factory=dict)
    latency_ms: float = 0.0
    trace_steps: list[TraceStep] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


class EvalCase(BaseModel):
    id: str
    category: str
    question: str
    expected_files: list[str] = Field(default_factory=list)
    expected_symbols: list[str] = Field(default_factory=list)
    reference_answer: str = ""
    should_abstain: bool = False


class EvalRunRequest(BaseModel):
    repository_id: str
    dataset_name: str = "demo_repo_eval.json"
    modes: list[RetrievalMode] = Field(
        default_factory=lambda: ["lexical", "dense", "hybrid", "hybrid_graph"]
    )
    top_k: int = Field(default=5, ge=1, le=20)
    run_answers: bool = True


class ModeMetrics(BaseModel):
    mode: RetrievalMode
    total_cases: int
    retrieval_cases: int
    precision_at_k: float
    recall_at_k: float
    mrr: float
    citation_validity_rate: float | None = None
    citation_coverage: float | None = None
    abstention_accuracy: float | None = None
    p50_latency_ms: float
    p95_latency_ms: float
    failures: list[dict[str, Any]] = Field(default_factory=list)


class EvalRunResult(BaseModel):
    run_id: str
    repository_id: str
    commit_sha: str
    dataset_name: str
    top_k: int
    created_at: str
    embedding_model: str
    llm_provider: str
    modes: list[ModeMetrics]
    notes: str = ""
