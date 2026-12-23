"""Health check endpoint reporting non-secret component status."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request

from app.models.schemas import HealthOut

root_router = APIRouter(tags=["health"])
router = APIRouter(prefix="/api", tags=["health"])


@root_router.get("/")
def root_status(request: Request) -> dict[str, str]:
    settings = request.app.state.settings
    return {
        "app": settings.reposage_app_name,
        "status": "ok",
        "health": "/api/health",
        "docs": "/docs",
    }


@router.get("/health", response_model=HealthOut)
def health_check(request: Request) -> HealthOut:
    state = request.app.state
    settings = state.settings
    db_ok = state.db.ping()
    qdrant_ok = state.vector_store.ping()
    llm = state.llm_provider
    embedder = state.embedder

    return HealthOut(
        status="ok" if (db_ok and qdrant_ok) else "degraded",
        app_name=settings.reposage_app_name,
        version=settings.reposage_app_version,
        database="ok" if db_ok else "error",
        vector_store="ok" if qdrant_ok else "error",
        llm_provider=llm.provider_name,
        llm_model=llm.model_id,
        gemini_key_configured=settings.has_gemini_key,
        embedding_provider=settings.reposage_embedding_provider,
        embedding_model=embedder.model_id,
        public_mode=settings.reposage_public_mode,
        byok_supported=True,
        vector_store_mode=getattr(state.vector_store, "mode", "local"),
        timestamp=datetime.now(UTC),
    )
