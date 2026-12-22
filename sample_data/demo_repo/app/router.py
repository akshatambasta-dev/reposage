"""Request router coordinating auth, destructive-action safety, cloud inference, and fallback."""

from __future__ import annotations

from app.auth import AuthPermissionError, verify_api_token
from app.cloud_client import CloudModelClient, CloudUnavailableError
from app.config import AppConfig
from app.local_fallback import LocalFallbackEngine
from app.safety import confirm_destructive_command, is_destructive_action


def route_request(
    command_text: str,
    api_token: str | None,
    *,
    confirmed: bool = False,
    config: AppConfig | None = None,
    cloud_client: CloudModelClient | None = None,
    local_engine: LocalFallbackEngine | None = None,
) -> dict[str, object]:
    """Route a voice command through auth, safety checks, cloud inference, and local fallback."""
    cfg = config or AppConfig()

    if not verify_api_token(api_token, expected_token=cfg.expected_api_token):
        raise AuthPermissionError("Invalid or missing API token.")

    if cfg.require_confirmation_for_destructive and is_destructive_action(command_text):
        gate = confirm_destructive_command(command_text, user_confirmed=confirmed)
        if not gate["allowed"]:
            return {
                "status": "confirmation_required",
                "provider": "safety_gate",
                "fallback_used": False,
                "reply": str(gate["reason"]),
            }

    client = cloud_client or CloudModelClient(
        model_name=cfg.cloud_model,
        timeout_seconds=cfg.cloud_timeout_seconds,
    )
    engine = local_engine or LocalFallbackEngine(model_name=cfg.local_model)

    try:
        reply = client.generate(command_text)
        return {
            "status": "ok",
            "provider": "cloud",
            "model": cfg.cloud_model,
            "fallback_used": False,
            "reply": reply,
        }
    except CloudUnavailableError as exc:
        if not cfg.enable_local_fallback:
            raise
        fallback_payload = engine.run_local_model(command_text, reason=str(exc))
        return {
            "status": "ok",
            **fallback_payload,
        }
