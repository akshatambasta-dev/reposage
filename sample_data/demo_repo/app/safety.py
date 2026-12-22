"""Safety checks for identifying and confirming potentially destructive user commands."""

from __future__ import annotations

import re

_DESTRUCTIVE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bdelete\b", re.IGNORECASE),
    re.compile(r"\bremove\b", re.IGNORECASE),
    re.compile(r"\bdrop\s+table\b", re.IGNORECASE),
    re.compile(r"\bwipe\b", re.IGNORECASE),
    re.compile(r"\bformat\s+disk\b", re.IGNORECASE),
    re.compile(r"\bfactory\s+reset\b", re.IGNORECASE),
    re.compile(r"\brm\s+-rf\b", re.IGNORECASE),
)


def is_destructive_action(command_text: str) -> bool:
    """Return True if a voice command matches known destructive action patterns."""
    if not command_text or not command_text.strip():
        return False
    return any(pattern.search(command_text) for pattern in _DESTRUCTIVE_PATTERNS)


def confirm_destructive_command(command_text: str, user_confirmed: bool) -> dict[str, object]:
    """Gate destructive voice commands behind explicit user confirmation.

    Returns a structured status dictionary indicating whether execution may proceed.
    """
    if user_confirmed:
        return {
            "allowed": True,
            "requires_confirmation": False,
            "reason": "Explicit user confirmation received for destructive action.",
            "command": command_text,
        }
    return {
        "allowed": False,
        "requires_confirmation": True,
        "reason": "This command looks potentially destructive. Please confirm before proceeding.",
        "command": command_text,
    }
