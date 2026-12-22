"""API token verification helpers for incoming voice-command requests."""

from __future__ import annotations

import hmac


class AuthPermissionError(PermissionError):
    """Raised when a caller provides a missing or invalid API token."""


def verify_api_token(token: str | None, expected_token: str = "demo-valid-token") -> bool:
    """Compare bearer tokens in constant time to avoid timing side channels."""
    if not token or not expected_token:
        return False
    return hmac.compare_digest(token.strip(), expected_token.strip())


def require_auth(authorization_header: str | None, expected_token: str = "demo-valid-token") -> str:
    """Extract and validate a Bearer token header, raising AuthPermissionError on failure."""
    if not authorization_header:
        raise AuthPermissionError("Missing Authorization header.")
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthPermissionError("Authorization header must use Bearer scheme.")
    token = parts[1].strip()
    if not verify_api_token(token, expected_token=expected_token):
        raise AuthPermissionError("Invalid API token.")
    return token
