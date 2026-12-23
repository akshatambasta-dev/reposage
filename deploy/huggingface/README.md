---
title: RepoSage API
emoji: 🕸️
colorFrom: blue
colorTo: slate
sdk: docker
app_port: 7860
pinned: false
license: mit
---

# RepoSage API

Read-only, evidence-grounded repository analysis backend powered by FastAPI, Tree-sitter, SQLite FTS5, Qdrant, LangGraph, and Gemini (Bring Your Own Key).

## Endpoints

- `GET /` — Root status probe (returns `{"app": "RepoSage", "status": "ok", ...}`)
- `GET /api/health` — Component health & public/BYOK mode status
- `GET /docs` — Interactive OpenAPI documentation

## Recommended Space Variables (Settings → Variables and secrets)

- `REPOSAGE_CORS_ORIGINS` — Your deployed Vercel frontend URL (e.g. `https://reposage.vercel.app`)
- `GEMINI_API_KEY` — Optional server fallback key (leave empty for pure Bring Your Own Key mode)
- `GITHUB_TOKEN` — Optional read-only token to raise GitHub API limits from 60 to 5,000 req/hr
- `REPOSAGE_EMBEDDING_PROVIDER` — Defaults to `hash` (`384` dims, \$0 cost); optionally `gemini` (`768` dims) if a server key is set
- `REPOSAGE_QDRANT_URL` / `REPOSAGE_QDRANT_API_KEY` — Optional Qdrant Cloud free-tier persistence
