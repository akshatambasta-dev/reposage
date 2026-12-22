# RepoSage — Learning Log (10-Part Curriculum)

Even though the complete RepoSage system is built up front, **learning is tracked one milestone part at a time** so you can build true, interview-ready engineering mastery.

> **Status Key:** `[ ]` Not started · `[~]` Studying · `[x]` Passed Independence Test

---

## Milestone Progress Tracker (Parts 1–10)

| Part | Milestone | Topic | Status | Key Files Studied | Understanding Check Passed | Independent Edit Done | Notes |
| :--- | :--- | :--- | :---: | :--- | :---: | :---: | :--- |
| **Part 1** | M0 | Project setup, `uv`, FastAPI & Pydantic settings | `[ ]` | `backend/pyproject.toml`, `settings.py`, `schemas.py` | `[ ]` | `[ ]` | — |
| **Part 2** | M1 | Local ingestion, manifest & path/secret security | `[ ]` | `settings.py`, ingestion & manifest modules | `[ ]` | `[ ]` | — |
| **Part 3** | M2 | Tree-sitter AST/CST parsing & symbol extraction | `[ ]` | Tree-sitter parser module, `schemas.py` | `[ ]` | `[ ]` | — |
| **Part 4** | M3 | Semantic chunking & SQLite lightweight code graph | `[ ]` | chunker module, `database/db.py` | `[ ]` | `[ ]` | — |
| **Part 5** | M4 | Embeddings, Qdrant, SQLite FTS5 & RRF hybrid retrieval | `[ ]` | `db.py` (`fts_search`), embedding/vector/retriever modules | `[ ]` | `[ ]` | — |
| **Part 6** | M5 | Gemini API abstraction, RAG prompts & citation validation | `[ ]` | LLM provider, prompt & citation validator modules | `[ ]` | `[ ]` | — |
| **Part 7** | M6 | Bounded LangGraph investigation workflow & read-only tools | `[ ]` | LangGraph workflow & tools modules | `[ ]` | `[ ]` | — |
| **Part 8** | M7 | React + TypeScript + Vite UI & SSE streaming | `[ ]` | `frontend/src/*`, SSE endpoint | `[ ]` | `[ ]` | — |
| **Part 9** | M8 | Evaluation dataset, metrics & retrieval ablations | `[ ]` | `scripts/run_eval.py`, `evaluation/*` | `[ ]` | `[ ]` | — |
| **Part 10** | M9–M10 | GitHub ingestion, incremental indexing, Docker & hardening | `[ ]` | GitHub ingestor, `Dockerfile`, `docker-compose.yml` | `[ ]` | `[ ]` | — |

---

## The Independence Test Rule

Do **not** change a part's status to `[x]` until you can honestly check all four:

1. **Explain without AI:** You can explain the concept, problem it solves, and trade-offs in plain language without reading notes.
2. **Trace the code:** Given an input, you can trace the exact functions, classes, and database writes involved in RepoSage.
3. **Name a limitation:** You can explain at least one realistic failure mode or limit of the current implementation.
4. **Make a small edit independently:** You completed the hands-on lab/edit challenge in that part's curriculum file and ran the relevant tests.

---

## Subject Mastery Checklist

### 1. Python & Backend Engineering
- [ ] `uv` lockfiles, dependency groups, and explicit package indexes (`pytorch-cpu`)
- [ ] Pydantic v2 models, `Field` constraints, `Literal` types, and `SecretStr`
- [ ] `pydantic-settings` configuration hierarchy and `.env` safety
- [ ] FastAPI routing, status codes, CORS, and OpenAPI schema generation
- [ ] SQLite thread safety (`threading.RLock`), WAL mode, and foreign key cascades

### 2. Code Intelligence
- [ ] Difference between regex, Python `ast`, CST/AST via Tree-sitter, and LSP/SCIP
- [ ] How Tree-sitter extracts functions, classes, imports, and call sites with line spans
- [ ] Semantic chunking vs. fixed-character sliding windows
- [ ] Representing directed code relationships (`DEFINES`, `IMPORTS`, `CALLS`, `REFERENCES`, `TESTS`, `ROUTE_HANDLES`) with confidence scores
- [ ] Static analysis limits (dynamic dispatch, reflection, runtime wiring)

### 3. Embeddings & Hybrid Retrieval
- [ ] Dense embeddings, vector dimensionality (`384`), and cosine similarity
- [ ] Lexical retrieval, inverted indexes, and BM25 in SQLite FTS5
- [ ] Query sanitization to prevent FTS5 syntax injection/errors
- [ ] Reciprocal Rank Fusion (RRF) and why rank-based fusion beats raw score addition
- [ ] 1-hop graph expansion to recover callers, callees, and tests

### 4. Grounded RAG & LLM Engineering
- [ ] Vendor-neutral LLM provider abstraction (`gemini`, `openai_compatible`, `mock`)
- [ ] Untrusted-evidence prompt framing and system/data separation
- [ ] Snapshot-pinned citation validation (`repository_id`, `commit_sha`, path, line range)
- [ ] Explicit abstention when evidence is missing or weak
- [ ] Token/character budgets and timeout handling

### 5. Bounded Agent Workflows
- [ ] LangGraph `StateGraph`: typed state, nodes, edges, and conditional routing
- [ ] Query classification driving tool selection
- [ ] Loop termination guarantees (`max_retries`, `max_tool_calls`, `stop_reason`)
- [ ] Persistent trace logging for auditability and debugging

### 6. Evaluation & Experimentation
- [ ] Designing a balanced evaluation set (including unanswerable/abstention cases)
- [ ] Computing `Precision@K`, `Recall@K`, and `MRR` by hand
- [ ] Measuring citation validity rate, citation coverage, and abstention accuracy
- [ ] Comparing `lexical` vs. `dense` vs. `hybrid` vs. `hybrid_graph` with P50/P95 latency

### 7. Security & Hardening
- [ ] Path-traversal and symlink escape prevention
- [ ] Secret/credential exclusion patterns and `SecretStr` hygiene
- [ ] Prompt-injection threat model for indexed repositories
- [ ] Read-only guarantees (zero code execution, zero shell commands)

### 8. Operations & UI
- [ ] Server-Sent Events (SSE) wire format and streaming progress updates
- [ ] Frontend state synchronization with backend citations and numbered source viewer
- [ ] Incremental indexing via SHA-256 content diffing
- [ ] Docker packaging, volume persistence, and non-secret health checks

---

## Study Session Notes

Use this space to log dates, tricky questions you missed during `QUIZ ME Part N`, and insights from exploring `sample_data/demo_repo`, `Lorraine`, `File2Base`, or `VoltVision`.

| Date | Part | Activity (`TEACH ME` / `QUIZ ME` / Lab) | Key Takeaway or Gap Found |
| :--- | :--- | :--- | :--- |
| _TBD_ | _Part 1_ | _Ready to begin_ | — |
