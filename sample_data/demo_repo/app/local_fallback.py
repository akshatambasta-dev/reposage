"""Offline/local fallback model engine used during cloud outages."""

from __future__ import annotations


def format_fallback_response(command_text: str, model_name: str, reason: str) -> dict[str, object]:
    """Build a consistent response payload describing a local fallback execution."""
    return {
        "provider": "local_fallback",
        "model": model_name,
        "fallback_used": True,
        "fallback_reason": reason,
        "reply": f"[local:{model_name}] Offline handling for: {command_text.strip()}",
    }


class LocalFallbackEngine:
    """Deterministic local fallback engine for resilient voice-command handling."""

    def __init__(self, model_name: str = "local-compact-v1") -> None:
        self.model_name = model_name

    def run_local_model(self, command_text: str, reason: str = "cloud_unavailable") -> dict[str, object]:
        """Run a lightweight local response handler when cloud inference is unreachable."""
        return format_fallback_response(
            command_text=command_text,
            model_name=self.model_name,
            reason=reason,
        )
