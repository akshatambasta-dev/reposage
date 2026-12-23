"""FastAPI application factory, lifespan wiring, CORS, and safe error handling."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import chat, evaluations, health, repositories
from app.api.request_context import SlidingWindowRateLimiter
from app.config.settings import Settings, get_settings
from app.database.db import Database
from app.evaluation.runner import EvaluationRunner
from app.graph.workflow import InvestigationRunner
from app.ingestion.indexer import RepositoryIndexer
from app.llm.provider import LLMProvider, create_llm_provider
from app.retrieval.embeddings import EmbeddingProvider, create_embedding_provider
from app.retrieval.hybrid import HybridRetriever
from app.retrieval.vector_store import QdrantVectorStore

logger = logging.getLogger(__name__)


def _resolve_repo_root() -> Path:
    # backend/app/main.py -> parents[2] is repo root
    return Path(__file__).resolve().parents[2]


def create_app(
    settings_override: Settings | None = None,
    embedding_provider: EmbeddingProvider | None = None,
    llm_provider: LLMProvider | None = None,
    qdrant_path_override: str | None = None,
) -> FastAPI:
    """Create and configure a RepoSage FastAPI application instance."""
    settings = settings_override or get_settings()
    logging.basicConfig(level=getattr(logging, settings.reposage_log_level.upper(), logging.INFO))

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        is_vercel = bool(os.getenv("VERCEL"))
        db_path = settings.reposage_db_path
        if is_vercel and db_path == Path("data/reposage.db"):
            db_path = Path("/tmp/reposage_data/reposage.db")
        db = Database(db_path)

        embedder = embedding_provider or create_embedding_provider(settings)
        if qdrant_path_override is not None:
            qdrant_path = qdrant_path_override
            vector_store = QdrantVectorStore(embedder=embedder, path=qdrant_path)
        else:
            qdrant_path = settings.reposage_qdrant_path
            if is_vercel and qdrant_path == "data/qdrant_storage":
                qdrant_path = "/tmp/reposage_data/qdrant_storage"
            vector_store = QdrantVectorStore(
                embedder=embedder,
                path=qdrant_path,
                url=(settings.reposage_qdrant_url.strip() or None),
                api_key=(settings.reposage_qdrant_api_key.get_secret_value().strip() or None),
            )
        llm = llm_provider or create_llm_provider(settings)

        indexer = RepositoryIndexer(
            db,
            settings,
            embedding_model=embedder.model_id,
            embedding_dim=embedder.dimension,
            vector_writer=vector_store,
        )
        retriever = HybridRetriever(db=db, vector_store=vector_store)
        investigation_runner = InvestigationRunner(
            db=db,
            retriever=retriever,
            llm_provider=llm,
            settings=settings,
        )

        repo_root = _resolve_repo_root()
        evaluation_runner = EvaluationRunner(
            db=db,
            retriever=retriever,
            investigation_runner=investigation_runner,
            datasets_dir=repo_root / "evaluation" / "datasets",
            results_dir=repo_root / "evaluation" / "results",
            embedding_model=embedder.model_id,
            llm_provider=f"{llm.provider_name}/{llm.model_id}",
        )

        app_instance.state.settings = settings
        app_instance.state.db = db
        app_instance.state.embedder = embedder
        app_instance.state.vector_store = vector_store
        app_instance.state.llm_provider = llm
        app_instance.state.indexer = indexer
        app_instance.state.retriever = retriever
        app_instance.state.investigation_runner = investigation_runner
        app_instance.state.evaluation_runner = evaluation_runner

        logger.info(
            "RepoSage started (llm=%s/%s, embedder=%s, qdrant=%s, vector_store_mode=%s, public_mode=%s)",
            llm.provider_name,
            llm.model_id,
            embedder.model_id,
            qdrant_path,
            getattr(vector_store, "mode", "local"),
            settings.reposage_public_mode,
        )
        if settings.reposage_public_mode and not settings.has_gemini_key:
            logger.info(
                "RepoSage is running in public BYOK mode; users supply their own Gemini API key per request."
            )
        try:
            yield
        finally:
            vector_store.close()
            db.close()

    app_instance = FastAPI(
        title=settings.reposage_app_name,
        version=settings.reposage_app_version,
        description="Read-only, evidence-grounded AI codebase investigation API.",
        lifespan=lifespan,
    )
    app_instance.state.rate_limiter = SlidingWindowRateLimiter()

    app_instance.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list or ["*"],
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-RepoSage-Session",
            "X-Gemini-API-Key",
            "X-GitHub-Token",
        ],
        expose_headers=["Retry-After"],
    )

    @app_instance.exception_handler(Exception)
    async def safe_global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s %s: %s", request.method, request.url.path, type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error."},
        )

    app_instance.include_router(health.root_router)
    app_instance.include_router(health.router)
    app_instance.include_router(repositories.router)
    app_instance.include_router(chat.router)
    app_instance.include_router(evaluations.router)

    return app_instance


app = create_app()
