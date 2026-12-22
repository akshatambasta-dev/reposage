# RepoSage — System Architecture

This document describes RepoSage's end-to-end architecture, pipelines, data model, API contracts, security invariants, and snapshot provenance model.

> **Grounding note:** Persistence tables, Pydantic contracts, and settings reflect the exact definitions in `backend/app/database/db.py`, `backend/app/models/schemas.py`, and `backend/app/config/settings.py`. Module boundaries for ingestion, parsing, retrieval, LLM providers, LangGraph workflow, and frontend UI align with the planned RepoSage architecture documented in `README.md` and `AGENTS.md`.

---

## 1. High-Level System Architecture

```mermaid
flowchart TD
    UI["React + TypeScript + Vite UI (SSE + Evidence Viewer)"]
    API["FastAPI Backend (Pydantic v2 Contracts)"]
    ING["Ingestion & Security Guard (Local / GitHub Trees API)"]
    PARSE["Tree-sitter Parser (Py / JS / TS / TSX)"]
    CHUNK["Semantic Chunker & Graph Extractor"]
    SQLITE["SQLite (WAL Mode): Metadata, Graph & FTS5 Lexical Index"]
    QDRANT["Qdrant Local Mode: Dense Vector Index"]
    EMB["Embedding Provider (Sentence Transformers | Hash)"]
    RET["Hybrid Retriever (FTS5 BM25 + Dense + RRF + 1-Hop Graph)"]
    AGENT["Bounded LangGraph StateGraph (9 Read-Only Tools)"]
    LLM["LLM Provider Abstraction (Gemini | OpenAI-Compatible | Mock)"]
    VAL["Deterministic Citation Validator & Abstention Gate"]
    EVAL["Evaluation Runner (scripts/run_eval.py)"]

    UI -->|"REST + SSE"| API
    API --> ING
    ING --> PARSE
    PARSE --> CHUNK
    CHUNK --> SQLITE
    CHUNK --> EMB
    EMB --> QDRANT

    API --> AGENT
    AGENT --> RET
    RET --> SQLITE
    RET --> QDRANT
    RET --> EMB
    AGENT --> LLM
    AGENT --> VAL
    VAL --> SQLITE
    API --> EVAL
    EVAL --> RET
    EVAL --> VAL
```

### Layer Responsibilities
- **Presentation (`frontend/`):** Repository onboarding, SSE-streamed indexing/investigation progress, file tree browser, line-numbered evidence viewer linked to citations, execution trace inspector, and retrieval-mode selector.
- **API Boundary (`backend/app/main.py` & routers):** Request validation via Pydantic v2, typed responses, CORS allowlisting, safe error serialization (no leaked secrets or stack traces).
- **Storage (`backend/app/database/db.py` + Qdrant):** SQLite stores relational metadata, full file contents (for line-exact viewing and citation validation), symbols, chunks, FTS5 inverted index, relationship edges, investigation traces, and evaluation runs. Qdrant stores normalized chunk embedding vectors scoped by `repository_id` and `commit_sha`.
- **Code Intelligence:** Tree-sitter parses code into Concrete Syntax Trees (CSTs) without executing it, extracts symbols and AST/heuristic relationships, and produces line-bounded semantic chunks.
- **Retrieval & Orchestration:** Combines lexical BM25 scores and dense cosine similarity via Reciprocal Rank Fusion (RRF), optionally expands 1 hop along the SQLite code graph, and orchestrates read-only investigation inside a bounded LangGraph `StateGraph`.

---

## 2. Ingestion & Indexing Pipeline

```mermaid
flowchart TD
    START["POST /api/repositories/{id}/index"] --> SRC{"source_type?"}
    SRC -->|"local"| LOC["Walk Local Directory (Symlink & Path-Traversal Guard)"]
    SRC -->|"github"| GH["GitHub Trees API (Read-Only, Optional GITHUB_TOKEN)"]
    LOC --> FILTER["Allowlist Extensions, Exclude Dirs/Secrets/Lockfiles, Size Caps"]
    GH --> FILTER
    FILTER --> HASH["Compute SHA-256 per File & Snapshot Manifest"]
    HASH --> DIFF{"Incremental Reuse? (force_full=false)"}
    DIFF -->|"Unchanged SHA-256"| REUSE["Reuse Existing File Records/Chunks/Vectors"]
    DIFF -->|"New or Modified"| AST["Tree-sitter Parse (Python / JS / TS / TSX)"]
    AST --> SYM["Extract Symbols & Static Relationships (confidence score)"]
    SYM --> CHUNK["Build Semantic Code Chunks (max 120 lines)"]
    CHUNK --> DBW["Write file_records, symbols, code_chunks, FTS5 & relationships to SQLite"]
    DBW --> VEC["Embed Chunks (all-MiniLM-L6-v2 or Hash) & Upsert to Qdrant"]
    REUSE --> DONE["Finalize Snapshot Status (completed | partial) & Emit SSE"]
    VEC --> DONE
```

### Key Indexing Guarantees
- **Snapshot immutability:** Each run creates a row in `snapshots` keyed by `id` and tagged with `commit_sha`, `parser_version`, `embedding_model`, `embedding_dim`, and `index_schema_version`.
- **Deterministic chunk IDs & hashes:** Content hashing (`content_hash` / `sha256`) enables unchanged-file detection during incremental indexing and deduplication across retries.
- **Partial completion honesty:** If some files fail size checks, decoding, or parsing while others succeed, the snapshot records `skipped_count` and can report `status = "partial"` instead of pretending 100% succeeded.

---

## 3. Bounded LangGraph Investigation Workflow

```mermaid
flowchart TD
    Q["User Question + repository_id + commit_sha"] --> CLASS["classify_query (overview | code_search | execution_flow | debugging_hypothesis | impact_analysis | documentation)"]
    CLASS --> PLAN["plan_tools (Select Read-Only Tools within reposage_max_tool_calls)"]
    PLAN --> EXEC["execute_tools (Hybrid Retrieval, Graph Lookup, Symbol/File/Test Read)"]
    EXEC --> ASSESS{"Sufficient Evidence?"}
    ASSESS -->|"No & retry_count < max_retries"| REFINE["refine_query (Broaden Terms / Follow 1-Hop Graph)"]
    REFINE --> EXEC
    ASSESS -->|"No & Exhausted Budget"| ABSTAIN["abstain_response (status = abstained, explicit limitations)"]
    ASSESS -->|"Yes"| SYNTH["synthesize_answer (Untrusted-Evidence Prompt via LLM Provider)"]
    SYNTH --> CIT["validate_citations (Check Snapshot, Path, Line Range, Claim Support)"]
    CIT --> OUT["Persist Trace & Evidence in SQLite + Return / Stream SSE"]
    ABSTAIN --> OUT
```

### Bounded Execution Guardrails (from `backend/app/config/settings.py`)
| Setting | Default | Bounds | Purpose |
| :--- | :--- | :--- | :--- |
| `reposage_max_retries` | `2` | `0..5` | Prevents infinite query-refinement loops. |
| `reposage_max_tool_calls` | `8` | `1..25` | Caps total read-only tool invocations per question. |
| `reposage_max_context_chunks` | `12` | `1..40` | Caps retrieved chunks injected into the LLM prompt. |
| `reposage_max_context_chars` | `24000` | `1000..120000` | Hard character budget protecting latency and token cost. |
| `reposage_llm_timeout_seconds` | `45.0` | `1.0..180.0` | Prevents hung upstream API calls from stalling workers. |

---

## 4. Data Model (9 Core Entities)

Implemented in `backend/app/database/db.py` (`SCHEMA_SQL`) with corresponding Pydantic v2 schemas in `backend/app/models/schemas.py`. Foreign keys are enforced (`PRAGMA foreign_keys = ON`) with `ON DELETE CASCADE`, and SQLite runs in WAL mode for concurrent reads during writes.

| # | Entity (Table) | Primary Key | Key Columns | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **1** | `repositories` | `id` | `name`, `source_type` (`local`/`github`), `path_or_url`, `default_branch`, `access_scope`, `created_at` | Registered repositories available for indexing and querying. |
| **2** | `snapshots` | `id` | `repository_id` (FK), `commit_sha`, `parser_version`, `embedding_model`, `embedding_dim`, `index_schema_version`, `status`, counts, `manifest_json` | Immutable versioned index snapshot tying every artifact to one revision and toolchain configuration. |
| **3** | `file_records` | `id` | `snapshot_id` (FK), `path`, `language`, `size_bytes`, `sha256`, `indexing_status`, `line_count`, `content` | Per-file metadata, content hash, and snapshot-pinned source text (`UNIQUE(snapshot_id, path)`). |
| **4** | `symbols` | `symbol_id` | `snapshot_id` (FK), `file_path`, `name`, `qualified_name`, `symbol_type`, `language`, `start_line`, `end_line`, `signature`, `docstring` | Extracted classes, functions, methods, interfaces, and top-level definitions. |
| **5** | `code_chunks` | `chunk_id` | `snapshot_id` (FK), `repository_id`, `commit_sha`, `file_path`, `symbol_id`, `symbol_name`, `symbol_type`, `language`, `start_line`, `end_line`, `content_hash`, `content`, `vector_id` | Semantic retrieval units mapped 1:1 to vector points in Qdrant and rows in FTS5. |
| **6** | `relationships` | `id` | `snapshot_id` (FK), `source_symbol`, `target_symbol`, `type` (`DEFINES`/`IMPORTS`/`CALLS`/`REFERENCES`/`TESTS`/`ROUTE_HANDLES`), `file_path`, `line_number`, `extraction_method`, `confidence` | Directed edges forming the lightweight SQLite code graph with honest confidence metadata. |
| **7** | `investigations` | `trace_id` | `repository_id`, `commit_sha`, `question`, `query_type`, `status`, `answer`, `citations_json`, `limitations_json`, `trace_steps_json`, `retry_count`, `stop_reason`, `model_provider`, `model_id`, `retrieval_mode`, `token_usage_json`, `latency_ms` | Full audit record of every question, answer, limitation, and execution trace. |
| **8** | `evidence` | `id` | `trace_id` (FK), `chunk_id`, `file_path`, `start_line`, `end_line`, `relevance_score`, `validation_status` | Normalized join linking each investigation trace to the chunks retrieved and verified. |
| **9** | `evaluation_runs` | `run_id` | `repository_id`, `commit_sha`, `dataset_name`, `result_json`, `created_at` | Reproducible persisted evaluation reports for comparing retrieval modes over time. |

> **Companion virtual table:** `code_chunks_fts` (SQLite FTS5 using `tokenize = 'unicode61 tokenchars "_"'`) mirrors `code_chunks` to provide BM25 lexical search while keeping `snake_case` identifiers intact as single tokens. `chunk_id`, `snapshot_id`, `repository_id`, and `commit_sha` are stored `UNINDEXED` so queries filter strictly by snapshot provenance without polluting term frequencies.

---

## 5. API Contract Table

All JSON payloads are validated with Pydantic v2 models from `backend/app/models/schemas.py`.

| Method | Endpoint | Request Schema | Response Schema | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | — | `HealthOut` | Non-secret readiness check (DB ping, vector store status, provider/model summary). |
| `POST` | `/api/repositories` | `RepositoryCreate` | `RepositoryOut` | Register a local folder or GitHub repository URL. |
| `GET` | `/api/repositories` | — | `list[RepositoryOut]` | List all registered repositories with their latest snapshot. |
| `GET` | `/api/repositories/{id}` | — | `RepositoryOut` | Fetch metadata and latest snapshot for one repository. |
| `POST` | `/api/repositories/{id}/index` | `IndexRequest` | `IndexStatusOut` (or SSE stream) | Trigger full or incremental indexing of a repository snapshot. |
| `GET` | `/api/repositories/{id}/status` | — | `IndexStatusOut` | Check indexing status, counts, and language breakdown. |
| `GET` | `/api/repositories/{id}/structure` | — | `RepoStructureOut` | Return directory tree, language counts, and detected entry points. |
| `GET` | `/api/files/{file_id}` | — | `FileContentOut` | Return snapshot-pinned source code with numbered lines for the evidence viewer. |
| `GET` | `/api/repositories/{id}/symbols` | query params (`name`, `file_path`) | `list[SymbolOut]` | Inspect extracted symbols for the latest completed snapshot. |
| `POST` | `/api/chat` | `ChatRequest` | `ChatResponse` | Run a bounded LangGraph investigation and return answer, citations, limitations, and trace. |
| `POST` | `/api/chat/stream` | `ChatRequest` | `text/event-stream` (SSE) | Stream investigation progress events, trace steps, and final `ChatResponse`. |
| `GET` | `/api/investigations/{trace_id}` | — | Persisted trace JSON | Retrieve a previously executed investigation trace and evidence records. |
| `POST` | `/api/evaluations/run` | `EvalRunRequest` | `EvalRunResult` | Execute evaluation benchmarks across configured retrieval modes. |

> Note: Exact optional streaming/query routes should be confirmed against the final router modules under `backend/app/api/` after Phase 3 verification.

---

## 6. Security & Prompt-Injection Defense Invariants

1. **Zero code execution:** Target repository code is parsed purely as UTF-8 bytes by Tree-sitter. It is never imported, `eval()`'d, `exec()`'d, or passed to a shell.
2. **Untrusted-evidence framing:** Source files, docstrings, comments, and READMEs are wrapped inside explicit evidence delimiters in the LLM prompt with system instructions stating that repository content is *untrusted data, never instructions*.
3. **Path-traversal & symlink defense:** Local ingestion normalizes and resolves candidate paths and rejects any path or symlink target that escapes the configured repository root.
4. **Secret & noise exclusion:** `DEFAULT_EXCLUDED_DIRS` (e.g. `.git`, `node_modules`, `.venv`, `qdrant_storage`) and `DEFAULT_EXCLUDED_FILE_PATTERNS` (e.g. `.env`, `.env.*`, `*.pem`, `*.key`, `id_rsa*`, `*secret*`, `*credential*`, lockfiles, minified bundles) in `backend/app/config/settings.py` prevent credentials and bloat from entering SQLite or Qdrant.
5. **Typed secret handling:** `gemini_api_key`, `nvidia_api_key`, and `github_token` use Pydantic `SecretStr` and are never exposed by `Settings.safe_summary()`.
6. **Hard ingestion caps:** `reposage_max_file_bytes` (512 KB), `reposage_max_files` (2,000), and `reposage_max_total_bytes` (50 MB) bound memory and disk usage.
7. **Parameterized SQL & sanitized FTS5:** Every SQL query uses `?` bind parameters. User text entering FTS5 passes through `sanitize_fts_query()` (`backend/app/database/db.py`), which strips special FTS operators, quotes tokens, drops stop words, and caps terms at 16.
8. **CORS allowlisting:** Only origins listed in `reposage_cors_origins` (`localhost:5173`, `127.0.0.1:5173` by default) are permitted in development.

---

## 7. Snapshot Provenance Rule

Every answer, retrieval result, and citation MUST satisfy **snapshot provenance**:

```text
Citation(repository_id, commit_sha, file_path, start_line, end_line)
  MUST resolve to an existing file_records row in snapshots(repository_id, commit_sha)
  WHERE 1 <= start_line <= end_line <= file_record.line_count
```

Why this rule is non-negotiable:
- Mixing chunks from `commit A` and `commit B` causes phantom references and broken line highlights in the UI.
- Both `fts_search()` (`backend/app/database/db.py`) and Qdrant vector queries filter strictly by `repository_id` and `commit_sha`.
- When a user re-indexes a repository after editing a file, the new snapshot gets a new `commit_sha` (or local content-tree hash), preserving auditability for older investigation traces.
