# RepoSage — AI Codebase Intelligence Agent

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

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

## Hosted Public Website Deployment

For a **\$0/month** public web deployment with **no credit card required**, deploy both the Vite frontend and FastAPI backend together on **Vercel Hobby** using **Vercel Services** ([`vercel.json`](vercel.json)) and Python Fluid Compute. A free-tier **Render** blueprint is also included as an alternative.

### 1. All-in-One on Vercel Hobby (Recommended \$0 Free)

Root [`vercel.json`](vercel.json) composes both services under one URL (zero CORS configuration needed):

- **Frontend (`frontend/`):** Static Vite build with SPA fallback to `/index.html`.
- **Backend (`backend/`):** Python FastAPI function (`main:app`, Fluid Compute, 300s max duration, lightweight deps without `sentence-transformers`/`torch`).
- **Recommended Vercel Environment Variables:**
  - `REPOSAGE_ENV=production`
  - `REPOSAGE_PUBLIC_MODE=true`
  - `REPOSAGE_EMBEDDING_PROVIDER=hash` (`384` dims, \$0 cost; or `gemini` with `768` dims if you set a server `GEMINI_API_KEY`)
  - `REPOSAGE_RATE_LIMIT_ENABLED=true`
  - `REPOSAGE_DATA_DIR=/tmp/reposage_data`, `REPOSAGE_DB_PATH=/tmp/reposage_data/reposage.db`, `REPOSAGE_QDRANT_PATH=/tmp/reposage_data/qdrant_storage`
  - *(Optional)* `GITHUB_TOKEN` (raises GitHub API limit from 60 to 5,000 req/hr) and `REPOSAGE_QDRANT_URL` / `REPOSAGE_QDRANT_API_KEY` for persistent free-tier Qdrant Cloud vectors.
- *Note:* Serverless `/tmp` storage is ephemeral across cold starts (public GitHub repos re-index in ~1–4s).

### 2. Backend Alternative: Render Free (`render.yaml`)

*(Note: Hugging Face Spaces now requires a paid PRO plan for Docker/Gradio compute Spaces.)* This repository includes a free-tier Render Blueprint in [`render.yaml`](render.yaml) that builds [`backend/Dockerfile.hosted`](backend/Dockerfile.hosted):

- **Lightweight image (512 MB–1 GB RAM friendly):** Excludes `sentence-transformers` and `torch`.
- **$0 Free-tier defaults (`plan: free`):** Targets Render's Free plan with **no paid persistent disk** (ephemeral `/app/data` resets on container restart and spins down after ~15 minutes of inactivity). Uses zero-cost `hash` embeddings (`REPOSAGE_EMBEDDING_PROVIDER=hash`, `REPOSAGE_EMBEDDING_DIM=384`) by default; optionally switch to `REPOSAGE_EMBEDDING_PROVIDER=gemini` with `REPOSAGE_EMBEDDING_DIM=768` if you configure a server `GEMINI_API_KEY`.
- **Public-mode defaults:** Sets `REPOSAGE_PUBLIC_MODE=true` and enables rate limiting (`REPOSAGE_RATE_LIMIT_ENABLED=true`).
- **Bring Your Own Key (BYOK):** End users can supply their own Gemini key per request. You can leave `GEMINI_API_KEY` empty for pure BYOK or set a fallback server key.
- **Optional environment variables to configure in Render:**
  - `REPOSAGE_CORS_ORIGINS` — your deployed Vercel frontend origin (comma-separated if multiple)
  - `GEMINI_API_KEY` — optional server default Gemini API key
  - `GITHUB_TOKEN` — optional read-only token for higher GitHub API rate limits
  - `REPOSAGE_QDRANT_URL` and `REPOSAGE_QDRANT_API_KEY` — optional, for Qdrant Cloud free tier persistent vectors

### 2. Frontend on Vercel (`frontend/vercel.json`)

Deploy the `frontend/` directory as a Vercel project:

- Set **Root Directory** to `frontend` (uses [`frontend/vercel.json`](frontend/vercel.json) with `framework: "vite"`, `buildCommand: "npm run build"`, `outputDirectory: "dist"`, and SPA rewrite to `/index.html`).
- Set the environment variable `VITE_API_BASE_URL` to your deployed Render backend URL (for example, your `https://<service-name>.onrender.com` URL without a trailing slash).

### Scaling Beyond 1 Instance

A single Render instance with a persistent `/app/data` disk works well for SQLite and embedded Qdrant storage. Because SQLite and on-disk Qdrant are local to one instance, **scaling beyond 1 backend instance** requires moving state to external managed services:

- **Vectors:** Configure **Qdrant Cloud** via `REPOSAGE_QDRANT_URL` and `REPOSAGE_QDRANT_API_KEY`.
- **Relational metadata / state:** Configure a **managed Postgres** database via `REPOSAGE_DATABASE_URL`.

---

## Security & Privacy

- **BYOK API Keys Stay Stateless:** When users bring their own Gemini API key, the frontend sends it per request via the `X-Gemini-API-Key` HTTP header. Keys are never stored in the server database.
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
