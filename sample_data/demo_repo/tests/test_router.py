"""Unit tests for request routing, auth validation, safety gates, and cloud fallback."""

from __future__ import annotations

import pytest

from app.auth import AuthPermissionError, verify_api_token
from app.cloud_client import CloudModelClient
from app.config import AppConfig
from app.local_fallback import LocalFallbackEngine
from app.router import route_request


def test_verify_api_token() -> None:
    assert verify_api_token("demo-valid-token", expected_token="demo-valid-token") is True
    assert verify_api_token("wrong-token", expected_token="demo-valid-token") is False
    assert verify_api_token(None, expected_token="demo-valid-token") is False


def test_route_request_rejects_invalid_token() -> None:
    with pytest.raises(AuthPermissionError):
        route_request("turn on lights", api_token="bad-token")


def test_route_request_uses_cloud_when_healthy() -> None:
    cfg = AppConfig()
    result = route_request(
        "set timer for 5 minutes",
        api_token=cfg.expected_api_token,
        config=cfg,
        cloud_client=CloudModelClient(simulate_outage=False),
    )
    assert result["status"] == "ok"
    assert result["provider"] == "cloud"
    assert result["fallback_used"] is False


def test_route_request_falls_back_to_local_on_cloud_outage() -> None:
    cfg = AppConfig(enable_local_fallback=True)
    result = route_request(
        "read my calendar",
        api_token=cfg.expected_api_token,
        config=cfg,
        cloud_client=CloudModelClient(simulate_outage=True),
        local_engine=LocalFallbackEngine(model_name="local-test-v1"),
    )
    assert result["status"] == "ok"
    assert result["provider"] == "local_fallback"
    assert result["fallback_used"] is True
    assert result["model"] == "local-test-v1"


def test_route_request_requires_confirmation_for_destructive_action() -> None:
    cfg = AppConfig(require_confirmation_for_destructive=True)
    blocked = route_request(
        "delete all backup files",
        api_token=cfg.expected_api_token,
        confirmed=False,
        config=cfg,
    )
    assert blocked["status"] == "confirmation_required"

    allowed = route_request(
        "delete all backup files",
        api_token=cfg.expected_api_token,
        confirmed=True,
        config=cfg,
    )
    assert allowed["status"] == "ok"
