export type SourceType = "local" | "github";

export type IndexingStatus =
  | "queued"
  | "running"
  | "completed"
  | "partial"
  | "failed";

export type RepoDisplayStatus = IndexingStatus | "not_indexed";

export type QueryType =
  | "overview"
  | "code_search"
  | "execution_flow"
  | "debugging_hypothesis"
  | "impact_analysis"
  | "documentation";

export type RetrievalMode = "lexical" | "dense" | "hybrid" | "hybrid_graph";

export type InvestigationStatus = "ok" | "partial" | "abstained" | "error";

export interface HealthOut {
  status: "ok" | "degraded";
  app_name: string;
  version: string;
  database: string;
  vector_store: string;
  llm_provider: string;
  llm_model: string;
  gemini_key_configured: boolean;
  embedding_provider: string;
  embedding_model: string;
  timestamp: string;
  public_mode?: boolean;
  byok_supported?: boolean;
  vector_store_mode?: string;
}

export interface RepositoryCreate {
  name?: string;
  source_type: SourceType;
  path_or_url: string;
  default_branch?: string;
  access_scope?: "private_local" | "public_github" | "scoped_github";
}

export interface SnapshotOut {
  id: string;
  repository_id: string;
  commit_sha: string;
  indexed_at: string;
  parser_version: string;
  embedding_model: string;
  embedding_dim: number;
  index_schema_version: string;
  status: IndexingStatus;
  file_count: number;
  chunk_count: number;
  symbol_count: number;
  relationship_count: number;
  skipped_count: number;
  error_message?: string | null;
  manifest_json?: string | null;
}

export interface RepositoryOut {
  id: string;
  name: string;
  source_type: SourceType;
  path_or_url: string;
  default_branch?: string | null;
  access_scope: string;
  created_at: string;
  latest_snapshot?: SnapshotOut | null;
}

export interface IndexRequest {
  force_full?: boolean;
  ref?: string;
  background?: boolean;
}

export interface IndexStatusOut {
  repository_id: string;
  status: RepoDisplayStatus;
  latest_snapshot?: SnapshotOut | null;
  languages: Record<string, number>;
}

export interface TreeNode {
  name: string;
  path: string;
  node_type: "dir" | "file";
  file_id?: string | null;
  language?: string | null;
  size_bytes?: number | null;
  children: TreeNode[];
}

export interface RepoStructureOut {
  repository_id: string;
  commit_sha: string;
  total_files: number;
  languages: Record<string, number>;
  entry_points: string[];
  tree: TreeNode[];
}

export type GraphNodeKind = "repo" | "dir" | "file" | "route";
export type GraphEdgeType =
  | "CONTAINS"
  | "IMPORTS"
  | "CALLS"
  | "REFERENCES"
  | "TESTS"
  | "ROUTE_HANDLES";

export interface GraphSymbolBrief {
  name: string;
  qualified_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  signature: string;
}

export interface GraphNodeOut {
  id: string;
  label: string;
  kind: GraphNodeKind;
  path: string;
  file_id?: string | null;
  parent_id?: string | null;
  language: string;
  line_count: number;
  size_bytes: number;
  is_entry_point: boolean;
  symbol_count: number;
  symbols: GraphSymbolBrief[];
  in_degree: number;
  out_degree: number;
}

export interface GraphEdgeOut {
  id: string;
  source: string;
  target: string;
  type: GraphEdgeType;
  source_symbol: string;
  target_symbol: string;
  line_number: number;
  confidence: number;
  extraction_method: string;
}

export interface RepoGraphOut {
  repository_id: string;
  repository_name: string;
  commit_sha: string;
  total_nodes: number;
  total_edges: number;
  languages: Record<string, number>;
  nodes: GraphNodeOut[];
  edges: GraphEdgeOut[];
}

export interface NumberedLine {
  line?: number;
  line_number?: number;
  text?: string;
  content?: string;
}

export interface FileContentOut {
  file_id: string;
  repository_id: string;
  snapshot_id: string;
  commit_sha: string;
  path: string;
  language: string;
  line_count: number;
  content: string;
  numbered_lines: NumberedLine[];
}

export interface Citation {
  repository_id: string;
  commit_sha: string;
  file_path: string;
  start_line: number;
  end_line: number;
  symbol: string;
  chunk_id: string;
  verified: boolean;
  claim_support?: number | null;
  validation_note?: string;
}

export interface TraceStep {
  step: string;
  node: string;
  summary: string;
  duration_ms: number;
  metadata: Record<string, unknown>;
}

export interface ChatRequest {
  repository_id: string;
  question: string;
  commit_sha?: string;
  retrieval_mode: RetrievalMode;
  top_k: number;
  max_retries?: number;
}

export interface ChatResponse {
  trace_id: string;
  repository_id: string;
  commit_sha: string;
  query_type: QueryType;
  status: InvestigationStatus;
  answer: string;
  citations: Citation[];
  limitations: string[];
  retry_count: number;
  stop_reason: string;
  model_provider: string;
  model_id: string;
  retrieval_mode: RetrievalMode;
  token_usage: Record<string, number>;
  latency_ms: number;
  trace_steps: TraceStep[];
}

export interface EvalRunRequest {
  repository_id: string;
  dataset_name: string;
  modes: RetrievalMode[];
  top_k: number;
  run_answers: boolean;
}

export interface EvalFailure {
  case_id?: string;
  id?: string;
  question?: string;
  category?: string;
  reason?: string;
  expected_files?: string[];
  retrieved_files?: string[];
  expected?: string[];
  actual?: string[];
  [key: string]: unknown;
}

export interface ModeMetrics {
  mode: RetrievalMode;
  total_cases: number;
  retrieval_cases: number;
  precision_at_k: number;
  recall_at_k: number;
  mrr: number;
  citation_validity_rate?: number | null;
  citation_coverage?: number | null;
  abstention_accuracy?: number | null;
  p50_latency_ms: number;
  p95_latency_ms: number;
  failures: EvalFailure[];
}

export interface EvalRunResult {
  run_id: string;
  repository_id: string;
  commit_sha: string;
  dataset_name: string;
  top_k: number;
  created_at: string;
  embedding_model: string;
  llm_provider: string;
  modes: ModeMetrics[];
  notes: string;
}

export interface CodeTarget {
  filePath: string;
  fileId?: string | null;
  startLine?: number;
  endLine?: number;
  symbol?: string;
  verified?: boolean;
  commitSha?: string;
}
