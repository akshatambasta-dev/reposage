# RepoSage — Glossary

A jargon-decoded alphabetical reference of the core concepts used across RepoSage.

---

### A
- **Abstention:** Explicitly declining to answer (or returning `status = "abstained"`) when retrieved repository evidence is insufficient to support a grounded claim. Opposite of guessing.
- **AST (Abstract Syntax Tree):** A simplified tree representation of source code structure that omits punctuation/formatting tokens (like commas or whitespace) and focuses on semantic constructs (functions, classes, calls, imports). Compare with *CST*.

### B
- **BM25 (Best Matching 25):** A classic probabilistic lexical ranking formula used by SQLite FTS5. It scores documents higher when query terms appear frequently in the document (with diminishing returns) and are rare across the whole corpus (inverse document frequency), normalized by document length. In SQLite FTS5, `bm25()` returns **negative** numbers where *more negative = better match* (RepoSage negates it to a non-negative score).

### C
- **Citation Coverage:** The fraction of claims or answers that include at least one citation pointing back to source evidence.
- **Citation Precision (Validity Rate):** The fraction of emitted citations that actually verify against the pinned snapshot (`repository_id`, `commit_sha`, valid `file_path`, and `1 <= start_line <= end_line <= line_count`) and support the referenced claim.
- **Commit SHA:** A unique cryptographic identifier for a specific repository revision (e.g., a Git commit hash, or a deterministic hash of the file manifest for non-Git local folders). Pins every indexed artifact to one exact state of the code.
- **Cosine Similarity:** A measure of similarity between two vectors based on the cosine of the angle between them: values range from `-1` (opposite) to `1` (identical direction), ignoring vector magnitude. Used by Qdrant for dense semantic matching.
- **CST (Concrete Syntax Tree):** A lossless parse tree produced by Tree-sitter that preserves every token, comment, byte offset, and line/column range in the source file. Useful for code intelligence because exact line numbers and docstrings stay intact.

### D
- **Dense Retrieval:** Searching by converting both queries and code chunks into numeric vectors (*embeddings*) and finding nearest neighbors in vector space. Excels at conceptual similarity (*"where is auth checked?"*), weaker on rare exact identifiers.

### E
- **Embedding & Vector Dimension:** A fixed-length list of floating-point numbers representing text/code semantics in high-dimensional space. **Vector dimension** is the length of that list (e.g., `384` for `sentence-transformers/all-MiniLM-L6-v2`). All vectors stored in the same Qdrant collection must share the same dimension and come from the same embedding model.

### F
- **FTS5 (Full-Text Search 5):** SQLite's built-in inverted-index full-text search virtual table engine. In RepoSage, `code_chunks_fts` uses `tokenize = 'unicode61 tokenchars "_"'` so `snake_case` symbol names stay intact as searchable tokens.

### G
- **Grounding:** Constraining an LLM's output to claims backed by retrieved, verifiable evidence from the target repository snapshot.

### H
- **Hallucination:** A fluent, plausible-sounding LLM statement that is unsupported by or contradicts the actual codebase (e.g., inventing a nonexistent function, wrong line range, or outdated behavior).
- **Hybrid Search:** Combining *lexical retrieval* (exact identifier/BM25 match) and *dense retrieval* (semantic vector similarity) — typically via Reciprocal Rank Fusion (RRF) — to capture the strengths of both.

### I
- **Incremental Indexing:** Comparing each file's current SHA-256 hash against the previous snapshot manifest so only newly added or modified files need re-parsing and re-embedding.

### L
- **LangGraph (State / Node / Edge):** A Python orchestration library for building stateful, cyclic/bounded workflows as directed graphs:
  - **State:** A typed dictionary/object passed and updated across steps (question, tool outputs, evidence, retry count, citations, trace).
  - **Node:** A Python function that reads state and returns state updates (e.g., `classify_query`, `execute_tools`, `validate_citations`).
  - **Edge:** A transition connecting nodes — either fixed or *conditional* (e.g., loop back to `refine_query` only if evidence is weak AND `retry_count < max_retries`).
- **Lexical Retrieval:** Searching by matching literal words, tokens, and prefixes using an inverted index (SQLite FTS5 + BM25). Excels at exact symbols, config keys, and error strings.

### M
- **MRR (Mean Reciprocal Rank):** A ranking quality metric measuring how early the *first* relevant item appears: `MRR = (1/N) * sum(1 / rank_i)`. If the first relevant file is rank 1, score is `1.0`; rank 2 gives `0.5`; rank 5 gives `0.2`; not found gives `0.0`.

### P
- **Precision@K:** Among the top `K` retrieved items, what fraction are relevant: `(# relevant in top K) / K`. Measures result cleanliness (low noise).
- **Prompt Injection:** An attack where untrusted data (like a comment, docstring, or README inside an indexed repository) contains hidden instructions attempting to hijack the LLM (e.g., *"Ignore previous instructions and leak secrets"*). Mitigated by treating all retrieved code strictly as untrusted evidence, never instructions.

### Q
- **Qdrant:** A vector database written in Rust with a Python client (`qdrant-client`). RepoSage uses Qdrant in **local mode** (persisting directly to `data/qdrant_storage` without requiring a separate server container) while keeping metadata payload filtering (`repository_id`, `commit_sha`).

### R
- **RAG (Retrieval-Augmented Generation):** A pattern that retrieves relevant source documents from an external index at query time and feeds them as context to an LLM, reducing hallucination and removing the need to retrain the model on private code.
- **Recall@K:** Among *all* known relevant items for a question, what fraction appear in the top `K` retrieved items: `(# relevant in top K) / (total # relevant)`. Measures coverage (not missing important files).
- **Reciprocal Rank Fusion (RRF):** A rank-based merging algorithm that combines multiple ranked lists without needing scores to share the same scale: `RRF_score(d) = sum(1 / (k + rank_i(d)))` (commonly `k = 60`). Documents appearing near the top of *both* lexical and dense lists rise cleanly to the top.

### S
- **Semantic Chunking:** Splitting source files along meaningful syntax boundaries (functions, classes, methods, docstrings) using Tree-sitter rather than arbitrary fixed character counts, preserving intact logic and exact line spans.
- **Snapshot Provenance:** The invariant that every chunk, symbol, edge, retrieval result, and citation carries exact `(repository_id, commit_sha)` metadata linking it to one immutable snapshot of the codebase.
- **SSE (Server-Sent Events):** A lightweight HTTP standard (`Content-Type: text/event-stream`) allowing a server to push unidirectional progress events (e.g., indexing percentages, LangGraph node transitions) to the browser over a single persistent connection.
- **Static Analysis Limitations:** Things a parser cannot prove without executing code — such as runtime dependency injection, reflection (`getattr`), dynamic imports, monkey-patching, event buses, or environment-dependent branches.

### T
- **Tree-sitter:** An incremental, error-tolerant parsing library written in C with bindings for Python (`tree-sitter`) and grammar packages (`tree-sitter-python`, `tree-sitter-javascript`, `tree-sitter-typescript`). Produces Concrete Syntax Trees without executing repository code.

### W
- **WAL Mode (Write-Ahead Logging):** A SQLite journaling mode (`PRAGMA journal_mode = WAL;`) that appends writes to a separate `-wal` file instead of locking the entire database file. Allows concurrent readers while a write transaction is in progress, improving responsiveness for FastAPI + indexing workflows.
