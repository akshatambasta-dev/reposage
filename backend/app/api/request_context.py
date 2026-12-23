"""Per-request tenant scoping, BYOK header extraction, and in-memory rate limiting."""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from collections import deque

from fastapi import Request

_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_WHITESPACE_RE = re.compile(r"\s")


def resolve_owner_id(request: Request) -> str:
    """Derive a stable, non-reversible owner identifier from X-RepoSage-Session."""
    val = request.headers.get("X-RepoSage-Session", "").strip()
    if _SESSION_ID_RE.fullmatch(val):
        digest = hashlib.sha256(val.encode("utf-8")).hexdigest()[:16]
        return f"sess_{digest}"
    return "default"


def _extract_secret_header(request: Request, header_name: str) -> str | None:
    value = request.headers.get(header_name, "").strip()
    if 10 <= len(value) <= 256 and not _WHITESPACE_RE.search(value):
        return value
    return None


def extract_byok_gemini_key(request: Request) -> str | None:
    """Return a validated X-Gemini-API-Key header value or None. Never log it."""
    return _extract_secret_header(request, "X-Gemini-API-Key")


def extract_byok_github_token(request: Request) -> str | None:
    """Return a validated X-GitHub-Token header value or None. Never log it."""
    return _extract_secret_header(request, "X-GitHub-Token")


def client_ip_from_request(request: Request) -> str:
    """Extract client IP using the first X-Forwarded-For entry when present."""
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        first_ip = forwarded.split(",", 1)[0].strip()
        if first_ip:
            return first_ip
    return request.client.host if request.client else "unknown"


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter keyed by (bucket, key)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def check(
        self,
        bucket: str,
        key: str,
        limit: int,
        window_seconds: int = 3600,
    ) -> tuple[bool, int]:
        """Record an attempt if under limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - window_seconds
        composite = (bucket, key)

        with self._lock:
            dq = self._hits.get(composite)
            if dq is None:
                dq = deque()
                self._hits[composite] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= limit:
                if dq:
                    retry_after_s = max(1, int(math.ceil(window_seconds - (now - dq[0]))))
                else:
                    retry_after_s = max(1, int(window_seconds))
                return False, retry_after_s

            dq.append(now)
            return True, 0
