# RepoSage — AI Codebase Intelligence Agent

[![Live App](https://img.shields.io/badge/Live%20App-reposage--gamma.vercel.app-7cc4fa?style=flat)](https://reposage-gamma.vercel.app)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> **Try it live:** **[https://reposage-gamma.vercel.app](https://reposage-gamma.vercel.app)** — paste any public GitHub repository URL to map its 3D dependency web and ask grounded questions with exact file-and-line citations. No account required.

RepoSage is a **read-only**, evidence-grounded AI codebase intelligence platform. It parses Python and JavaScript/TypeScript repositories with Tree-sitter, indexes semantic chunks in **Qdrant** and lexical identifiers in **SQLite FTS5**, tracks code relationships in a lightweight **SQLite code graph**, and runs a **bounded LangGraph investigation workflow** powered by the **Gemini API** (`google-genai`).

Every claim in an answer is validated against an immutable indexed snapshot (`repository_id` + `commit_sha`) with exact file paths and line ranges. When evidence is insufficient, RepoSage explicitly abstains.

---

## Key Features

- **3D Codebase Web & Liquid Glass UI:** Interactive visual map of files, modules, and code relationships built with React, TypeScript, and Vite.
- **Plain-English Grounded Answers with Verified Citations:** Answers are backed by exact file paths and line ranges checked against the indexed snapshot — with honest abstention when evidence is missing.
- **Bring Your Own Gemini API Key (BYOK):** Users can supply their own Gemini API key per request via the `X-Gemini-API-Key` header without storing it on the server.
- **Async Background Indexing:** Non-blocking indexing pipeline with live Server-Sent Events (SSE) progress streaming.
- **Session Isolation:** Scoped sessions keep user repositories and conversations separated in public deployments.
- **GitHub Raw-Content Fast Fetcher & Local Private-Folder Mode:** Index public (or token-scoped) GitHub repositories directly without running repository code, or run locally / in Docker to inspect private folders on your own machine.

---

## Architecture Summary

```text
React + TypeScript + Vite UI (3D Codebase Web, Liquid Glass UI, SSE Progress, Evidence Viewer)
        │
        ▼
FastAPI Backend (Pydantic v2 contracts, session isolation, optional rate limits)
  ├── Ingestion (Local Repo + GitHub raw-content fetcher, secret/path/size guard, SHA-256 manifest)
  ├── Parsing (Tree-sitter for Python / JS / TS / TSX + semantic chunking + relationships)
  ├── Indexing (SQLite metadata/code graph + SQLite FTS5 + Qdrant local or Qdrant Cloud)
  ├── Retrieval (lexical | dense | hybrid RRF | hybrid + 1-hop graph expansion)
  ├── Embeddings (sentence-transformers locally | Gemini gemini-embedding-001 hosted | hash offline)
  ├── LLM Abstraction (Gemini | OpenAI-compatible/NIM | Mock)
  ├── LangGraph Workflow (bounded retries, read-only tools, citation validator)
  └── Evaluation Suite (Precision@K, Recall@K, MRR, Citation Validity, Abstention, Latency)
```

---

## Local / Docker Quickstart

Run RepoSage locally to inspect private repositories on your own machine. Local and Docker defaults keep `REPOSAGE_PUBLIC_MODE=false` so you can browse local folders out of the box.

### Option A: Docker Compose (Recommended for Local Private Folders)

```bash
docker compose up --build
```

- Frontend UI: `http://localhost:8080`
- Backend API & health check: `http://localhost:8000/api/health`

To inspect private local folders inside Docker, add read-only volume mounts under the `backend` service in `docker-compose.yml` (for example `- /path/to/my-repo:/workspace/my-repo:ro`), then connect `/workspace/my-repo` in the UI.

Copy any optional environment overrides (such as `GEMINI_API_KEY`, `GITHUB_TOKEN`, or `REPOSAGE_EMBEDDING_PROVIDER`) into your shell or a root `.env` file before running `docker compose up --build`.

### Option B: Local Development (`uv` + Node.js)

#### Prerequisites
- Python **3.12+** and [`uv`](https://docs.astral.sh/uv/)
- Node.js **20+** (on Windows PowerShell, use `npm.cmd` / `npx.cmd` if `.ps1` script execution is restricted)
- Optional: A **Gemini API key** (`GEMINI_API_KEY`). Without a key, set `REPOSAGE_LLM_PROVIDER=mock` and `REPOSAGE_EMBEDDING_PROVIDER=hash` for offline testing and demos.

#### 1. Backend Setup (`uv`)
```powershell
cd backend
Copy-Item .env.example .env   # Add GEMINI_API_KEY if using Gemini
uv sync
uv run uvicorn app.main:app --reload --port 8000
```
Health check: `http://localhost:8000/api/health`

#### 2. Frontend Setup (Vite + React + TS)
```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```
Open `http://localhost:5173`.

#### 3. Connect a Repository
RepoSage works out of the box with the included `sample_data/demo_repo`. To analyze a local repository, click **Connect Local Repo** in the UI (or call `POST /api/repositories`) with its directory path:
```json
{
  "name": "my-repo",
  "source_type": "local",
  "path_or_url": "C:/path/to/my-repo"
}
```
Then click **Index** (or call `POST /api/repositories/{id}/index`).

#### 4. Run Tests, Lint & Evaluation Benchmark
```powershell
cd backend
uv run ruff check .
uv run pytest -v
uv run python ../scripts/run_eval.py
```
The evaluation script writes reproducible JSON and Markdown reports to `evaluation/results/`.

---

## Security & API Key Privacy

RepoSage uses **Bring Your Own Key (BYOK)** on the public site so you stay in control of your API usage and credentials. You don't have to take our word for it — the entire request path is open-source and verifiable:

- **Tab-Only Storage by Default:** Keys entered in the web app are kept in `sessionStorage` (wiped automatically when you close the tab) unless you explicitly opt in to remembering them in your browser. See [`frontend/src/services/api.ts`](frontend/src/services/api.ts).
- **Stateless Request Header — Never Stored or Logged:** Your Gemini key is forwarded only in the `X-Gemini-API-Key` HTTPS header for the active request, used in-memory to call the Gemini API, and immediately discarded. It is never written to SQLite, Qdrant, disk, or server logs. Verify directly in [`backend/app/api/request_context.py`](backend/app/api/request_context.py) and [`backend/app/api/chat.py`](backend/app/api/chat.py).
- **Verify in 10 Seconds:** Open your browser's DevTools → **Network** tab while asking a question. RepoSage has zero third-party analytics, trackers, or telemetry endpoints — requests only go to `/api/*`.
- **Use a Free, Revocable Key (or Run Locally):** You can generate a free-tier key in [Google AI Studio](https://aistudio.google.com/apikey) and revoke it anytime, or run RepoSage locally via Docker above so keys never leave your own machine.
- **Strictly Read-Only Analysis:** RepoSage never executes repository code, install scripts, or LLM-generated shell commands.
- **Secret, Lockfile & Binary Exclusion:** Ingestion guards exclude common secret files (such as `.env` files and private keys), lockfiles, binaries, and oversized files/repositories while enforcing path-traversal checks.
- **Untrusted Evidence Boundary:** Indexed repository contents are treated strictly as untrusted data/evidence, never as instructions to the agent.

---

## Explicit Non-Goals (MVP)

- No automatic code edits or pull request creation.
- No multi-agent swarm for its own sake.
- No dedicated graph database (Neo4j) or Redis until scale justifies it.
- Static call/reference edges carry confidence scores and distinguish verified facts from inferences.

---

## Documentation Index
- [`docs/PROJECT_VISION.md`](docs/PROJECT_VISION.md) — Vision, principles & scope
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Architecture & data flow diagrams
- [`docs/DECISION_LOG.md`](docs/DECISION_LOG.md) — Key engineering trade-offs
- [`docs/GLOSSARY.md`](docs/GLOSSARY.md) — Core terminology reference

---

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Akshat Ambasta.
