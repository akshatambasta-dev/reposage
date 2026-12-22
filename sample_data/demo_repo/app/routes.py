"""HTTP route handlers exposing the voice-command assistant endpoints."""

from __future__ import annotations

from app.auth import AuthPermissionError, require_auth
from app.config import AppConfig
from app.router import route_request


class _MinimalApp:
    """Lightweight decorator registry simulating FastAPI-style routes without external deps."""

    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], object] = {}

    def get(self, path: str):
        def _register(fn):
            self.routes[("GET", path)] = fn
            return fn

        return _register

    def post(self, path: str):
        def _register(fn):
            self.routes[("POST", path)] = fn
            return fn

        return _register


app = _MinimalApp()


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Return service liveness metadata."""
    return {"status": "ok", "service": "voice-assistant-demo"}


@app.post("/api/voice-command")
def handle_voice_command(
    payload: dict[str, object],
    authorization: str | None = None,
) -> dict[str, object]:
    """Authenticate and route a voice command submitted to POST /api/voice-command."""
    cfg = AppConfig()
    try:
        token = require_auth(authorization, expected_token=cfg.expected_api_token)
    except AuthPermissionError as exc:
        return {"status": "unauthorized", "error": str(exc)}

    command_text = str(payload.get("command", ""))
    confirmed = bool(payload.get("confirmed", False))
    return route_request(command_text, token, confirmed=confirmed, config=cfg)
