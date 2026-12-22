"""Primary cloud model client with timeout and outage signaling."""

from __future__ import annotations


class CloudUnavailableError(RuntimeError):
    """Raised when the remote cloud inference service times out or is unavailable."""


class CloudModelClient:
    """Thin client wrapper around the primary cloud language model."""

    def __init__(
        self,
        model_name: str = "cloud-voice-v1",
        timeout_seconds: float = 5.0,
        simulate_outage: bool = False,
    ) -> None:
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.simulate_outage = simulate_outage

    def generate(self, prompt: str) -> str:
        """Send a prompt to the cloud model or raise CloudUnavailableError on outage."""
        if self.simulate_outage:
            raise CloudUnavailableError(
                f"Cloud model '{self.model_name}' timed out after {self.timeout_seconds:.1f}s."
            )
        cleaned = prompt.strip()
        return f"[cloud:{self.model_name}] Executed command: {cleaned}"
