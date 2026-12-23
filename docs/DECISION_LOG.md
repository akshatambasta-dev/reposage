# RepoSage — Architecture Decision Log (ADR)

This log records the major engineering decisions in RepoSage, why each choice was made, the alternatives considered, and the known trade-offs.

---

## ADR-001: Python 3.12 + `uv` (with CPU PyTorch Index)
- **Status:** Accepted
- **Context:** RepoSage needs modern Python typing, fast tree-sitter/Qdrant/LangGraph compatibility, reproducible dependency resolution, and a lightweight local footprint without requiring CUDA GPUs on student laptops.
- **Decision:** Target `requires-python = ">=3.12"` managed by `uv` (`backend/pyproject.toml` + `backend/uv.lock`), pinning `torch` to the explicit `pytorch-cpu` index (`https://download.pytorch.org/whl/cpu`).
- **Alternatives Considered:**
  - `pip` + `requirements.txt` (slower, weaker lockfile determinism).
  - Poetry / Conda (heavier environment management than `uv`).
  - Default PyPI PyTorch wheel (downloads multi-gigabyte CUDA binaries unused in local CPU inference).
- **Trade-offs & Limits:** CPU inference for embeddings is slower than GPU on very large repositories, but installs cleanly and predictably across Windows, macOS, and Linux.

---

## ADR-002: FastAPI + Pydantic v2 over Flask
- **Status:** Accepted
- **Context:** RepoSage exposes structured JSON contracts, async streaming (SSE), and strict validation for paths, limits, retrieval modes, and citations.
- **Decision:** Use FastAPI with Pydantic v2 (`backend/app/models/schemas.py`) and `pydantic-settings` (`backend/app/config/settings.py`).
- **Alternatives Considered:**
  - Flask (simpler micro-framework, but lacks built-in request/response validation, native async SSE ergonomics, and automatic OpenAPI docs).
  - Django / DRF (too heavy; ORM and admin features add unnecessary complexity when SQLite queries are explicit and readable).
- **Trade-offs & Limits:** Slightly steeper concept curve (async handlers, dependency injection, Pydantic validation) — directly worth learning for modern Python backend engineering.

---

## ADR-003: Tree-sitter (Python/JS/TS/TSX) over Regex or Python `ast`
- **Status:** Accepted
- **Context:** RepoSage must accurately parse both Python and JavaScript/TypeScript/TSX repositories, extract exact line ranges for symbols and calls, and tolerate minor syntax errors without crashing.
- **Decision:** Use `tree-sitter` with `tree-sitter-python`, `tree-sitter-javascript`, and `tree-sitter-typescript` grammars.
- **Alternatives Considered:**
  - Regex heuristics (brittle on nested functions, multiline signatures, comments, and strings).
  - Standard library Python `ast` (great for Python, useless for JS/TS/TSX, fails on syntax errors).
  - Language servers / LSP / SCIP (higher accuracy for cross-file types, but much harder to install, sandboxing is heavier, and setup breaks easily across repos).
- **Trade-offs & Limits:** Tree-sitter gives syntax trees, not full semantic type resolution. Dynamic calls, reflection, and monkey-patching cannot be resolved statically, so edges record `extraction_method` and `confidence`.

---

## ADR-004: SQLite + FTS5 Lightweight Code Graph over Neo4j / Redis
- **Status:** Accepted
- **Context:** RepoSage needs relational metadata, full-text lexical search with BM25, and 1-hop relationship traversal (`DEFINES`, `IMPORTS`, `CALLS`, `REFERENCES`, `TESTS`, `ROUTE_HANDLES`) with minimal local infrastructure.
- **Decision:** Store metadata, file snapshots, chunks, FTS5 virtual table (`code_chunks_fts`), relationships, investigation traces, and evaluation runs in a single SQLite file (`WAL` mode + `PRAGMA foreign_keys = ON`) in `backend/app/database/db.py`.
- **Alternatives Considered:**
  - Neo4j (expressive Cypher graph queries, but requires a separate JVM server container and extra operational overhead disproportionate to single-repo MVP scale).
  - PostgreSQL + `pg_trgm` / `tsvector` + Redis (great for multi-tenant cloud deployments, overkill for local single-user analysis).
- **Trade-offs & Limits:** SQLite is single-writer (mitigated by `threading.RLock` + WAL mode). Deep multi-hop graph analytics across millions of edges would eventually justify a dedicated graph engine or Postgres.

---

## ADR-005: Qdrant Local Mode + Sentence Transformers (with `HashEmbeddingProvider` Fallback)
- **Status:** Accepted
- **Context:** RepoSage needs semantic vector search scoped strictly by `repository_id` and `commit_sha`, plus fast, deterministic offline automated tests that never wait for model downloads or network calls.
- **Decision:** Use `qdrant-client` in local disk mode (`data/qdrant_storage`) paired with a pluggable embedding interface: `sentence_transformers` (`sentence-transformers/all-MiniLM-L6-v2`, 384 dims) for real semantic search, and a deterministic `hash` provider for CI/unit tests and offline demos.
- **Alternatives Considered:**
  - FAISS (fast ANN library, lacks native metadata filtering and persistent payload storage without custom wrappers).
  - Chroma / hosted Pinecone / Weaviate (hosted services add API keys and cost; Qdrant local mode shares the exact same API as Qdrant server for painless future migration).
  - External embedding APIs only (would break offline tests and add per-chunk billing during indexing experiments).
- **Trade-offs & Limits:** `HashEmbeddingProvider` tests pipeline wiring and determinism, **not** true semantic similarity; real retrieval quality evaluations should clearly state which embedding provider produced the metrics.

---

## ADR-006: Gemini API (`google-genai`, `gemini-4-hydrogen`) Behind Vendor-Neutral Abstraction
- **Status:** Accepted
- **Context:** RepoSage uses an LLM to synthesize cited answers and refine queries, but must avoid vendor lock-in and support offline testing when no API key is configured.
- **Decision:** Default to the official `google-genai` SDK (`gemini-4-hydrogen`), wrapped behind a provider abstraction supporting `gemini`, `openai_compatible` (e.g., NVIDIA NIM, Ollama), and deterministic `mock` (`backend/app/config/settings.py`).
- **Alternatives Considered:**
  - Calling the Gemini SDK directly inside graph nodes (couples business logic to one vendor and makes testing slow/expensive).
  - Hard-requiring an API key at startup (blocks onboarding and offline evaluation).
- **Trade-offs & Limits:** Lowest-common-denominator provider interfaces can hide vendor-specific features like advanced caching or native structured output options; adapters must gracefully handle differences.

---

## ADR-007: Bounded LangGraph `StateGraph` over Unconstrained Multi-Agent Swarms
- **Status:** Accepted
- **Context:** Some codebase questions require iterative evidence gathering (e.g. searching a symbol, reading callers, checking tests), while unbounded ReAct loops risk runaway latency, token spend, and confusing failures.
- **Decision:** Model investigation as a single typed, bounded LangGraph `StateGraph` with explicit `retry_count`, `reposage_max_retries`, `reposage_max_tool_calls`, `reposage_max_context_chunks`, `reposage_max_context_chars`, and `stop_reason`.
- **Alternatives Considered:**
  - Single-shot RAG chain (simpler, but struggles on multi-step `execution_flow` and `impact_analysis` queries where initial hits only point to the next symbol).
  - Unconstrained multi-agent swarm (harder to debug, higher token cost, unpredictable termination, no measurable benefit for single-repository read-only Q&A).
- **Trade-offs & Limits:** Slightly more rigid than open-ended agents; if a complex question needs more than `reposage_max_tool_calls` hops, RepoSage intentionally stops with partial evidence and explicit limitations rather than spiraling.

---

## ADR-008: Deterministic Python for Parsing, Hashing, RRF, and Citation Checks — LLM Only for Synthesis
- **Status:** Accepted
- **Context:** Asking an LLM to parse ASTs, compute hashes, merge rankings, or grade whether its own citations exist introduces nondeterminism, latency, and hallucination.
- **Decision:** Keep all structural and verification logic deterministic in Python: SHA-256 manifests, Tree-sitter extraction, chunk boundary math, FTS5 sanitization, RRF rank fusion, and citation verification against `file_records`. Reserve the LLM strictly for synthesis and optional bounded query refinement.
- **Alternatives Considered:**
  - LLM-as-indexer or LLM-as-only-verifier (expensive, slow, non-reproducible).
- **Trade-offs & Limits:** Deterministic claim-support scoring (lexical/token overlap heuristics) can miss paraphrased faithfulness or flag valid abstractions; it is a fast safety floor, not a substitute for human evaluation.

---

## ADR-009: React 19 + TypeScript + Vite + SSE Streaming
- **Status:** Accepted
- **Context:** Users need a responsive UI that shows live indexing progress, streamed investigation trace steps, clickable `file:line` citations, and a line-numbered evidence viewer.
- **Decision:** Build a typed React + TypeScript + Vite single-page app consuming FastAPI REST endpoints and Server-Sent Events (SSE) for unidirectional real-time progress updates.
- **Alternatives Considered:**
  - WebSockets (bidirectional complexity not needed when the client sends one question and receives progress events).
  - Server-rendered templates / Streamlit (faster initial prototype, weaker split-pane evidence viewer and interactive trace UX).
- **Trade-offs & Limits:** Requires running a separate frontend dev server (or Docker/static build in production) and careful CORS configuration (`reposage_cors_origins`).

---

## ADR-010: Read-Only MVP & Strict Untrusted-Evidence Prompt Framing
- **Status:** Accepted
- **Context:** Indexing arbitrary local or GitHub repositories exposes an AI system to prompt injection (e.g., malicious instructions inside READMEs or code comments) and accidental secret exfiltration.
- **Decision:** Enforce read-only analysis with zero repository code execution, zero shell-tool access, path/symlink containment, secret exclusion patterns, `SecretStr` config fields, and explicit prompt boundaries marking all retrieved snippets as untrusted evidence.
- **Alternatives Considered:**
  - Sandboxed execution tools (e.g., running `pytest` inside target repos) — deferred until isolated container sandboxing is truly needed and hardened.
- **Trade-offs & Limits:** RepoSage cannot verify runtime-only behavior (dynamic SQL, live env vars, failing tests) and must explicitly disclose those static-analysis limits in answers.

---

## ADR-011: Rate-Limit-Safe GitHub Raw Fetching, Gemini Failover & Plain-English Synthesis
- **Status:** Accepted
- **Context:** Testing RepoSage against real public GitHub repositories (`lorraine`, `file2base`, `portfolio-site-akshat`, `voltvixion-site`) exposed four production bottlenecks: (1) fetching one REST `/git/blobs/{sha}` call per file exhausted the 60 req/hr unauthenticated GitHub limit; (2) unhandled `GitHubIngestionError` returned HTTP `500`; (3) transient `503`/`429` spikes on `gemini-4-hydrogen` caused hangs or errors; and (4) robotic chunk-header dumps and grouped citations like `[a.py:1-5, b.py:1-4]` hurt readability and citation parsing.
- **Decision:**
  - Fetch public GitHub file contents via `raw.githubusercontent.com/{owner}/{repo}/{commit_sha}/{path}` using a bounded 6-worker thread pool (falling back to `/git/blobs/` on 403/404 and keeping `Authorization` headers strictly off `raw.githubusercontent.com`), reserving GitHub REST calls to 3 metadata requests per index.
  - Attach `status_code` to `GitHubIngestionError` so `/api/repositories/{repo_id}/index` returns clean `400`/`401`/`403`/`404`/`429`/`502` responses.
  - Disable hidden SDK retries and add model failover in `GeminiLLMProvider` (`gemini-4-hydrogen` -> `gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`), plus a grounded local `MockLLMProvider` fallback in `workflow.py`.
  - Rewrite `SYSTEM_INSTRUCTION` and `MockLLMProvider` to answer in simplified, plain English (`Short Answer` / `How It Works` / `Where to Look`), strip synthetic chunk headers, resolve relative JS/TS/Python imports in `/graph`, match absent-tech checks against both raw lowercase words and camelCase tokens (catching `GraphQL`, `MongoDB`), pin explicitly named files and overview anchor files, and parse grouped bracket citations in `CitationValidator`.
- **Trade-offs & Limits:** Failover adds ~1–2s when the primary model returns `503`, and `raw.githubusercontent.com` is only used for public repositories (private repositories remain on the authenticated Git Blobs REST API).

---

## ADR-012: Open-Source Release + Hosted Public Mode (BYOK, Async Indexing, Lightweight Gemini Embeddings & Session Isolation)
- **Status:** Accepted
- **Context:** Launching RepoSage as an open-source tool with a public hosted website requires protecting the operator's Gemini quota, avoiding HTTP request timeouts on long indexes, shrinking the Docker image below 1 GB RAM (removing heavy PyTorch/`sentence-transformers`), isolating anonymous visitors' repositories, and documenting local/Docker private-folder analysis.
- **Decision:**
  - License the repository under **MIT** (`LICENSE`) and ship both local/Docker (`docker-compose.yml`, `REPOSAGE_PUBLIC_MODE=false`) and hosted deployment blueprints (`backend/Dockerfile.hosted`, `render.yaml`, `frontend/vercel.json`).
  - Support stateless **Bring Your Own Key (BYOK)** via `X-Gemini-API-Key` (and optional `X-GitHub-Token`) headers stored only in browser `localStorage`, never persisted in SQLite or logs, paired with a thread-safe sliding-window IP rate limiter (`429` + `Retry-After`).
  - Add `owner_id` session tenant isolation (`X-RepoSage-Session` hashed to `sess_<sha256[:16]>`) across `repositories`, `file_records` lookups, and `investigations` with idempotent SQLite schema migration.
  - Add non-blocking background indexing (`background=True` returning HTTP `202` + status polling + duplicate-enqueue guard).
  - Add `GeminiEmbeddingProvider` (`gemini-embedding-001` with `RETRIEVAL_DOCUMENT`/`CODE_RETRIEVAL_QUERY` task types and L2 normalization below 3072 dims) and a `VectorStore` ABC with Qdrant Cloud URL support (`REPOSAGE_QDRANT_URL`).
- **Trade-offs & Limits:** Anonymous session isolation keeps casual visitors separate without forcing login, but commercial multi-device private repos should still add GitHub OAuth + managed Postgres (`REPOSAGE_DATABASE_URL`) and Qdrant Cloud when scaling beyond a single instance.
