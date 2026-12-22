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

from app.models.schemas import ChatRequest, ChatResponse, TraceStep

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["chat"])


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/chat", response_model=ChatResponse)
def chat_investigate(payload: ChatRequest, request: Request) -> ChatResponse:
    runner = request.app.state.investigation_runner
    try:
        return runner.run(payload)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chat/stream")
async def chat_investigate_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    runner = request.app.state.investigation_runner
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, dict[str, Any]] | None] = asyncio.Queue()

    def _on_step(step: TraceStep) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, ("step", step.model_dump()))

    def _worker() -> None:
        try:
            response = runner.run(payload, on_step=_on_step)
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
    record = request.app.state.db.get_investigation(trace_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"Investigation '{trace_id}' not found.")
    return record
