"""Chat investigation endpoints (sync, SSE streaming, and persisted trace lookup)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.api.request_context import (
    client_ip_from_request,
    extract_byok_gemini_key,
    resolve_owner_id,
)
from app.llm.provider import GeminiLLMProvider
from app.models.schemas import ChatRequest, ChatResponse, TraceStep

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["chat"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _enforce_chat_rate_limit(request: Request) -> None:
    settings = request.app.state.settings
    if not settings.reposage_rate_limit_enabled:
        return
    allowed, retry_after = request.app.state.rate_limiter.check(
        "chat",
        client_ip_from_request(request),
        limit=settings.reposage_rate_limit_chat_per_hour,
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Chat rate limit exceeded. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )


def _resolve_chat_llm(request: Request) -> GeminiLLMProvider | None:
    settings = request.app.state.settings
    byok_key = extract_byok_gemini_key(request)
    if byok_key:
        return GeminiLLMProvider(
            api_key=byok_key,
            model_id=settings.reposage_gemini_model,
            fallback_models=settings.gemini_fallback_models_list,
            max_retries=min(settings.reposage_max_retries, 2),
        )
    if (
        settings.reposage_public_mode
        and settings.reposage_llm_provider.strip().lower() == "gemini"
        and not settings.has_gemini_key
    ):
        raise HTTPException(
            status_code=400,
            detail="Add your Gemini API key in the API Key settings to ask questions on this public instance.",
        )
    return None


@router.post("/chat", response_model=ChatResponse)
def chat_investigate(payload: ChatRequest, request: Request) -> ChatResponse:
    _enforce_chat_rate_limit(request)
    override = _resolve_chat_llm(request)
    owner_id = resolve_owner_id(request)
    runner = request.app.state.investigation_runner
    try:
        return runner.run(payload, owner_id=owner_id, llm_provider_override=override)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chat/stream")
async def chat_investigate_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    _enforce_chat_rate_limit(request)
    override = _resolve_chat_llm(request)
    owner_id = resolve_owner_id(request)
    runner = request.app.state.investigation_runner
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def _on_step(step: TraceStep) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, ("step", step.model_dump()))

    def _worker() -> None:
        try:
            response = runner.run(
                payload,
                owner_id=owner_id,
                llm_provider_override=override,
                on_step=_on_step,
            )
            loop.call_soon_threadsafe(queue.put_nowait, ("result", response.model_dump()))
        except (LookupError, ValueError) as exc:
            loop.call_soon_threadsafe(queue.put_nowait, ("error", {"detail": str(exc)}))
        except Exception as exc:
            logger.exception("Investigation stream failed: %s", type(exc).__name__)
            loop.call_soon_threadsafe(
                queue.put_nowait,
                ("error", {"detail": "Investigation failed unexpectedly."}),
            )
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, None)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()

    async def event_generator() -> AsyncIterator[str]:
        while True:
            item = await queue.get()
            if item is None:
                break
            event_name, data = item
            yield _format_sse(event_name, data)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/investigations/{trace_id}")
def get_investigation(trace_id: str, request: Request) -> dict[str, Any]:
    owner_id = resolve_owner_id(request)
    record = request.app.state.db.get_investigation(trace_id, owner_id=owner_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Investigation '{trace_id}' not found.")
    return record
