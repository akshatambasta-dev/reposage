# RepoSage — Project Vision

## Core Promise

> **RepoSage turns any Python or JavaScript/TypeScript codebase into an inspectable, snapshot-pinned, evidence-grounded knowledge system — answering architectural, debugging, and impact questions with verified `file:line` citations and honestly abstaining when the evidence is not there.**

Instead of asking a general-purpose LLM to guess what a codebase does from memory or raw copy-pasted snippets, RepoSage combines deterministic static code intelligence (Tree-sitter parsing, semantic chunking, SQLite FTS5 lexical search, Qdrant vector search, and a lightweight SQLite code graph) with a bounded LangGraph investigation workflow that treats every line of repository text as **untrusted evidence**, never executable instructions.

---

## The Problem RepoSage Solves

Understanding an unfamiliar or growing codebase is slow and error-prone:

1. **Keyword search misses intent.** Searching with `grep` finds exact identifiers, but fails on conceptual questions like *"Where is authentication validated before a route runs?"*
2. **Naive vector search misses exact symbols.** Embedding-only RAG often blurs together similar-looking files while failing to locate an exact function name, error code, or config key like `REPOSAGE_MAX_RETRIES`.
3. **Unstructured chat wrappers hallucinate.** Pasting arbitrary snippets into an LLM produces fluent answers with fabricated file paths, outdated line numbers, or overconfident claims based on partial context.
4. **Repository snapshots drift.** An answer without a pinned `commit_sha` (or deterministic local snapshot hash) silently becomes wrong the moment a file changes.
5. **Security and prompt injection risks.** Letting an AI agent run shell commands or blindly follow comments inside third-party repositories exposes the developer's machine and leaks secrets like `.env` files or API keys.

RepoSage solves these problems by separating **deterministic code analysis and verification** from **bounded LLM synthesis**.

---

## Six Guiding Principles

| # | Principle | What It Means in RepoSage |
| :--- | :--- | :--- |
| **1** | **Evidence before fluency** | An answer is only as good as its verifiable citations. A polished paragraph with an invalid line range fails validation. When retrieved evidence is weak, RepoSage explicitly abstains (`status = "abstained"`). |
| **2** | **Read-only by default** | The MVP never executes repository code, never runs LLM-generated shell commands, and never modifies source files or opens pull requests. |
| **3** | **Version-aware** | Every file, symbol, chunk, graph edge, retrieval hit, and citation is tagged with `repository_id` and `commit_sha` (snapshot provenance). |
| **4** | **Inspectable workflow** | Every investigation persists a structured `trace_steps` log showing the query classification, tools called, retry count, stop reason, token usage, latency, and citation validation notes. |
| **5** | **Small testable components** | Ingestion, path/secret filtering, Tree-sitter parsing, chunking, FTS5 search, vector search, RRF fusion, citation validation, and LangGraph orchestration are independent modules with unit and integration tests. |
| **6** | **Measured improvements** | Retrieval choices (`lexical`, `dense`, `hybrid`, `hybrid_graph`) are evaluated against labeled datasets using Precision@K, Recall@K, MRR, citation validity, abstention accuracy, and P50/P95 latency — never gut feeling. |

---

## Target Users

- **Solo developers and students** investigating their own growing portfolio projects or preparing for technical interviews grounded in real code they wrote.
- **Software engineering interns and junior engineers** onboarding onto unfamiliar Python / JS / TS repositories who need fast, traceable maps of entry points, call flows, and tests.
- **Code reviewers and maintainers** tracing callers, callees, imports, and blast radius (`impact_analysis`) before changing a shared function or schema.
- **AI/ML engineering learners** studying practical RAG, hybrid retrieval, AST parsing, bounded agent workflows, and evaluation methodology inside one end-to-end codebase.

---

## Target Test & Portfolio Repositories

RepoSage is designed to be demonstrated and studied against both a built-in fixture repository and real portfolio repositories:

| Repository | Role | Source Type |
| :--- | :--- | :--- |
| **`sample_data/demo_repo`** | Built-in reproducible fixture repository bundled with RepoSage for automated tests, offline evaluation (`demo_repo_eval.json`), and first-run onboarding. | Local directory |
| **`Lorraine`** | User portfolio repository for real-world local ingestion, structure exploration, and cross-file flow investigation. | Local directory (user-registered) |
| **`File2Base`** | User portfolio repository for testing mixed code/config analysis, symbol lookup, and impact tracing. | Local directory (user-registered) |
| **`VoltVision`** | User portfolio repository for testing architecture questions, retrieval quality comparisons, and citation grounding on a real project. | Local directory (user-registered) |

> **Privacy note:** Local portfolio repositories (`Lorraine`, `File2Base`, `VoltVision`) are registered at runtime by path with `access_scope = "private_local"`. Their source code is never committed into RepoSage, and secret-matching files (`.env*`, `*.key`, `*.pem`, `*secret*`, `*credential*`) are skipped during ingestion.

---

## Scope: MVP vs. Later Enhancements vs. Explicit Non-Goals

### In Scope (MVP — Implemented Across Parts 1–10)
- **Backend & Persistence:** Python 3.12+, `uv`, FastAPI, Pydantic v2 typed contracts, SQLite (WAL mode + FTS5), Qdrant local mode.
- **Ingestion & Security:** Local directory ingestion and read-only GitHub Trees API ingestion, SHA-256 content-addressed manifest, symlink/path-traversal defense, extension allowlist, secret/lockfile denylist, file/total size limits.
- **Code Intelligence:** Tree-sitter parsing for Python, JavaScript, TypeScript, and TSX; symbol extraction; AST-aware semantic chunking; lightweight SQLite code graph (`DEFINES`, `IMPORTS`, `CALLS`, `REFERENCES`, `TESTS`, `ROUTE_HANDLES`) with extraction method and confidence score.
- **Hybrid Retrieval:** Lexical (SQLite FTS5 + BM25), dense (Qdrant + Sentence Transformers `all-MiniLM-L6-v2` or offline `HashEmbeddingProvider`), Reciprocal Rank Fusion (RRF), and 1-hop graph expansion.
- **Grounded RAG & Citation Validation:** Vendor-neutral LLM provider abstraction (`gemini` with `gemini-4-hydrogen`, `openai_compatible`, and offline `mock`), untrusted-evidence prompt framing, deterministic citation verification against the pinned snapshot, and abstention when evidence is weak.
- **Bounded Investigation Agent:** LangGraph `StateGraph` with explicit query classification, bounded read-only tools, retry cap (`reposage_max_retries`), tool call cap (`reposage_max_tool_calls`), context budget, and persistent execution traces.
- **Frontend UI:** React + TypeScript + Vite interface with repository connection, live SSE progress streaming, file tree & numbered evidence viewer, chat investigation panel, trace inspector, and retrieval comparison view.
- **Evaluation & Hardening:** Evaluation runner (`scripts/run_eval.py`) comparing all four retrieval modes, incremental snapshot diffing, Docker Compose packaging, and CI/lint checks.

### Later Enhancements (Post-MVP)
- Additional Tree-sitter grammars (Go, Rust, Java, C++).
- Deeper cross-file type resolution and LSP / SCIP-backed call graphs.
- Background job queue (e.g., for very large multi-thousand-file repositories).
- Multi-user authentication, tenant isolation, and encrypted secret storage for hosted deployments.
- Reranking model stage (cross-encoder) evaluated as an ablation against RRF.
- GitHub PR diff summarization (still read-only) and scheduled incremental re-indexing.

### Explicit Non-Goals
- **No repository code execution:** RepoSage never imports, runs, or executes tests inside target repositories.
- **No LLM-generated shell commands:** The agent cannot invoke `bash`, `powershell`, `git push`, or arbitrary subprocesses.
- **No automatic code editing or PR creation:** RepoSage explains and investigates; humans write and commit edits.
- **No unconstrained multi-agent swarms:** A single bounded `StateGraph` is easier to test, bound, debug, and explain than cooperating autonomous personas.
- **No heavy infrastructure by default:** No Neo4j, Redis, or Kafka until measured scale proves SQLite + local Qdrant is insufficient.
- **No fabricated certainty:** Static analysis cannot resolve every dynamic dispatch, reflection call, or runtime plugin; RepoSage marks heuristic edges with lower confidence and reports limitations explicitly.

---

## Learning Goal Alongside Product Delivery

RepoSage is intentionally structured as a **learn-after-build 10-part curriculum** under [`docs/curriculum/README.md`](curriculum/README.md). Every engineering concept is explained from fundamentals, mapped to real files, tested with hands-on break-it exercises, and verified via interactive `QUIZ ME Part N` checks tracked in [`docs/LEARNING_LOG.md`](LEARNING_LOG.md).
