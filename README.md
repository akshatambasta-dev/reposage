# RepoSage — AI Codebase Intelligence Agent

RepoSage is a **read-only**, evidence-grounded AI codebase intelligence platform. It parses Python and JavaScript/TypeScript repositories with Tree-sitter, indexes semantic chunks in **Qdrant** (local mode) and lexical identifiers in **SQLite FTS5**, tracks code relationships in a lightweight **SQLite code graph**, and runs a **bounded LangGraph investigation workflow** powered by the **Gemini API** (`google-genai`).

Every claim in an answer is validated against an immutable indexed snapshot (`repository_id` + `commit_sha`) with exact file paths and line ranges. When evidence is insufficient, RepoSage explicitly abstains.

---

## Architecture Summary

```text
React + TypeScript + Vite UI (SSE Progress + Evidence Viewer)
        │
        ▼
FastAPI Backend (Pydantic v2 contracts)
  ├── Ingestion (Local Repo + GitHub Trees API, secret/path/size guard, SHA-256 manifest)
  ├── Parsing (Tree-sitter for Python / JS / TS / TSX + semantic chunking + relationships)
  ├── Indexing (SQLite metadata/code graph + SQLite FTS5 + Qdrant local vectors)
  ├── Retrieval (lexical | dense | hybrid RRF | hybrid + 1-hop graph expansion)
  ├── LLM Abstraction (Gemini `gemini-4-hydrogen` | OpenAI-compatible/NIM | Mock)
  ├── LangGraph Workflow (bounded retries, 9 read-only tools, citation validator)
  └── Evaluation Suite (Precision@K, Recall@K, MRR, Citation Validity, Abstention, Latency)
```

---

## Explicit Non-Goals (MVP)

- **Read-only by default:** Never executes repository code or LLM-generated shell commands.
- **No automatic edits or PR creation.**
- **No multi-agent swarm for its own sake.**
- **No dedicated graph database (Neo4j) or Redis until scale justifies it.**
- **Static analysis honesty:** Marks static call/reference edges with confidence scores and distinguishes verified facts from inferences.

---

## Quickstart (Local Development)

### Prerequisites
- Python **3.12+** and [`uv`](https://docs.astral.sh/uv/)
- Node.js **20+** (on Windows PowerShell, use `npm.cmd` / `npx.cmd` if `.ps1` script execution is restricted)
- Optional: A **Gemini API key** (`GEMINI_API_KEY`). Without a key, set `REPOSAGE_LLM_PROVIDER=mock` and `REPOSAGE_EMBEDDING_PROVIDER=hash` for offline testing/demos.

### 1. Backend Setup (`uv`)
```powershell
cd backend
Copy-Item .env.example .env   # Add GEMINI_API_KEY if using Gemini
uv sync
uv run uvicorn app.main:app --reload --port 8000
```
Health check: `http://localhost:8000/api/health`

### 2. Frontend Setup (Vite + React + TS)
```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```
Open `http://localhost:5173`.

### 3. Run Tests & Lint
```powershell
cd backend
uv run ruff check .
uv run pytest -v
```

### 4. Run the Retrieval Evaluation Benchmark
```powershell
cd backend
uv run python ../scripts/run_eval.py
```
Outputs reproducible JSON and Markdown reports to `evaluation/results/`.

### 5. Register Your Local Portfolio Repositories
RepoSage works out of the box with the included `sample_data/demo_repo`. To analyze your own local repositories (**Lorraine**, **File2Base**, **VoltVision**), click **Connect Local Repo** in the UI (or `POST /api/repositories`) and provide the local directory path, e.g.:
```json
{
  "name": "Lorraine",
  "source_type": "local",
  "path_or_url": "C:/path/to/Lorraine"
}
```
Then click **Index** (or `POST /api/repositories/{id}/index`).

### 6. Optional Docker Setup
```powershell
docker compose up --build
```

---

## Documentation Index
- [`docs/PROJECT_VISION.md`](docs/PROJECT_VISION.md) — Vision, principles & scope
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Architecture & data flow diagrams
- [`docs/DECISION_LOG.md`](docs/DECISION_LOG.md) — Key engineering trade-offs
- [`docs/GLOSSARY.md`](docs/GLOSSARY.md) — Core terminology reference
