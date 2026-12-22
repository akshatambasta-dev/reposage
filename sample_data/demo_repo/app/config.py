"""Runtime configuration for the voice assistant demo repository."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AppConfig:
    """Typed configuration for cloud inference, timeouts, and local fallback."""

    cloud_model: str = "cloud-voice-v1"
    local_model: str = "local-compact-v1"
    cloud_timeout_seconds: float = 5.0
    enable_local_fallback: bool = True
    require_confirmation_for_destructive: bool = True
    expected_api_token: str = "demo-valid-token"
