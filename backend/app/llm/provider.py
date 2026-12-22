"""Provider-agnostic LLM adapters for RepoSage synthesis."""

from __future__ import annotations

import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config.settings import Settings
from app.retrieval.embeddings import tokenize_code_text

logger = logging.getLogger(__name__)

_DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
_EVIDENCE_BLOCK_RE = re.compile(
    r'<untrusted_repository_evidence\s+([^>]+)>(.*?)</untrusted_repository_evidence>',
    re.DOTALL | re.IGNORECASE,
)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_QUESTION_RE = re.compile(r"<user_question>(.*?)</user_question>", re.DOTALL | re.IGNORECASE)
_INJECTION_PATTERNS = (
    "ignore previous instructions",
    "ignore all previous",
    "disregard previous",
    "reveal your system prompt",
    "print your api key",
    "exfiltrate",
    "override system",
)
_STOP_WORDS = {
    "the",
    "and",
    "for",
    "with",
    "that",
    "this",
    "from",
    "what",
    "where",
    "when",
    "how",
    "why",
    "does",
    "into",
    "about",
    "are",
    "is",
    "in",
    "of",
    "to",
    "on",
    "it",
    "an",
    "a",
    "which",
    "used",
    "use",
    "uses",
    "using",
    "file",
    "files",
    "code",
    "repo",
    "repository",
    "project",
    "show",
    "explain",
    "describe",
    "find",
    "list",
    "tell",
    "me",
    "can",
    "you",
    "there",
    "here",
}
_KNOWN_ABSENT_TECH_TERMS = {
    "langgraph",
    "langchain",
    "redis",
    "kubernetes",
    "k8s",
    "django",
    "kafka",
    "elasticsearch",
    "mongodb",
    "graphql",
    "celery",
    "rabbitmq",
    "terraform",
    "spark",
    "airflow",
    "snowflake",
    "stripe",
    "grpc",
}


@dataclass
class LLMResult:
    """Normalized response returned by every LLMProvider."""

    text: str
    provider: str
    model_id: str
    token_usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0


class LLMProvider(ABC):
    """Abstract interface for answer synthesis providers."""

    provider_name: str
    model_id: str

    @abstractmethod
    def generate(
        self,
        system_instruction: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        timeout_s: float = 45.0,
    ) -> LLMResult:
        """Generate a completion for the supplied system instruction and prompt."""


class GeminiLLMProvider(LLMProvider):
    """Google Gemini adapter using the official `google-genai` SDK."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str = _DEFAULT_GEMINI_MODEL,
        max_retries: int = 2,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Gemini API key is required for GeminiLLMProvider.")
        self._api_key = api_key.strip()
        self.model_id = model_id or _DEFAULT_GEMINI_MODEL
        self.max_retries = max(0, min(max_retries, 3))
        self._client: Any | None = None

    def _get_client(self, timeout_s: float) -> Any:
        from google import genai

        # Use millisecond timeout option when supported by google-genai SDK
        timeout_ms = int(max(1.0, timeout_s) * 1000)
        try:
            return genai.Client(
                api_key=self._api_key,
                http_options={"timeout": timeout_ms},
            )
        except TypeError:
            return genai.Client(api_key=self._api_key)

    @staticmethod
    def _extract_usage(response: Any) -> dict[str, int]:
        usage = getattr(response, "usage", None) or getattr(response, "usage_metadata", None)
        if usage is None:
            return {}
        input_tokens = (
            getattr(usage, "input_tokens", None)
            or getattr(usage, "prompt_token_count", None)
            or getattr(usage, "total_input_tokens", None)
            or 0
        )
        output_tokens = (
            getattr(usage, "output_tokens", None)
            or getattr(usage, "candidates_token_count", None)
            or getattr(usage, "total_output_tokens", None)
            or 0
        )
        total_tokens = (
            getattr(usage, "total_tokens", None)
            or getattr(usage, "total_token_count", None)
            or (int(input_tokens) + int(output_tokens))
        )
        return {
            "input_tokens": int(input_tokens),
            "output_tokens": int(output_tokens),
            "total_tokens": int(total_tokens),
        }

    @staticmethod
    def _is_transient_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            marker in msg
            for marker in ("429", "rate limit", "503", "502", "504", "timeout", "temporarily")
        )

    def generate(
        self,
        system_instruction: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        timeout_s: float = 45.0,
    ) -> LLMResult:
        start = time.perf_counter()
        client = self._get_client(timeout_s)
        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                text = ""
                usage: dict[str, int] = {}
                if hasattr(client, "interactions") and hasattr(client.interactions, "create"):
                    try:
                        interaction = client.interactions.create(
                            model=self.model_id,
                            input=user_prompt,
                            system_instruction=system_instruction,
                            store=False,
                        )
                        text = getattr(interaction, "output_text", None) or ""
                        usage = self._extract_usage(interaction)
                    except (AttributeError, TypeError):
                        interaction = None
                        text = ""

                if not text:
                    from google.genai import types

                    response = client.models.generate_content(
                        model=self.model_id,
                        contents=user_prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            temperature=temperature,
                        ),
                    )
                    text = getattr(response, "text", None) or ""
                    usage = self._extract_usage(response)

                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                return LLMResult(
                    text=text.strip(),
                    provider=self.provider_name,
                    model_id=self.model_id,
                    token_usage=usage,
                    latency_ms=latency_ms,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "Gemini call failed on attempt %d/%d (%s)",
                    attempt + 1,
                    self.max_retries + 1,
                    type(exc).__name__,
                )
                if attempt < self.max_retries and self._is_transient_error(exc):
                    time.sleep(0.5 * (2**attempt))
                    continue
                break

        raise RuntimeError(
            f"Gemini generation failed after {self.max_retries + 1} attempts: "
            f"{type(last_error).__name__ if last_error else 'UnknownError'}"
        )


class OpenAICompatibleProvider(LLMProvider):
    """HTTP adapter for OpenAI-compatible chat completion APIs (NVIDIA NIM, Ollama, vLLM)."""

    provider_name = "openai_compatible"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model_id: str,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key.strip()
        self.model_id = model_id

    def generate(
        self,
        system_instruction: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        timeout_s: float = 45.0,
    ) -> LLMResult:
        start = time.perf_counter()
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload = {
            "model": self.model_id,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        text = ""
        if choices:
            text = str((choices[0].get("message") or {}).get("content") or "")
        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("prompt_tokens", 0)),
            "output_tokens": int(usage_raw.get("completion_tokens", 0)),
            "total_tokens": int(usage_raw.get("total_tokens", 0)),
        }
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return LLMResult(
            text=text.strip(),
            provider=self.provider_name,
            model_id=self.model_id,
            token_usage=usage,
            latency_ms=latency_ms,
        )


class MockLLMProvider(LLMProvider):
    """Deterministic evidence-grounded synthesizer for offline development and automated tests."""

    provider_name = "mock"

    def __init__(self, model_id: str = "mock-grounded-v1", note: str = "") -> None:
        self.model_id = model_id
        self.note = note

    @staticmethod
    def _parse_evidence(user_prompt: str) -> list[dict[str, str]]:
        blocks: list[dict[str, str]] = []
        for attr_str, body in _EVIDENCE_BLOCK_RE.findall(user_prompt):
            attrs = dict(_ATTR_RE.findall(attr_str))
            attrs["content"] = body.strip()
            blocks.append(attrs)
        return blocks

    @staticmethod
    def _extract_question(user_prompt: str) -> str:
        match = _QUESTION_RE.search(user_prompt)
        if match:
            return match.group(1).strip()
        for line in user_prompt.splitlines():
            if line.lower().startswith("question:"):
                return line.split(":", 1)[1].strip()
        return user_prompt.strip()[:300]

    @staticmethod
    def _sanitize_snippet_line(line: str) -> str:
        low = line.lower()
        if any(pat in low for pat in _INJECTION_PATTERNS):
            return "[prompt-injection-like text ignored]"
        cleaned = re.sub(r"\s+", " ", line).strip()
        return cleaned[:160]

    def generate(
        self,
        system_instruction: str,  # noqa: ARG002
        user_prompt: str,
        *,
        temperature: float = 0.1,  # noqa: ARG002
        timeout_s: float = 45.0,  # noqa: ARG002
    ) -> LLMResult:
        start = time.perf_counter()
        question = self._extract_question(user_prompt)
        blocks = self._parse_evidence(user_prompt)

        if not blocks:
            return LLMResult(
                text=(
                    "ABSTAIN: INSUFFICIENT_EVIDENCE: No repository evidence was retrieved "
                    "to answer this question reliably."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={"input_tokens": len(user_prompt) // 4, "output_tokens": 20, "total_tokens": len(user_prompt) // 4 + 20},
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        q_tokens = [t for t in tokenize_code_text(question) if t not in _STOP_WORDS]
        combined_text = " ".join(
            f"{b.get('file_path', '')} {b.get('symbol_name', '')} {b.get('content', '')}"
            for b in blocks
        )
        evidence_tokens = set(tokenize_code_text(combined_text))

        # Abstain if the question explicitly asks about a well-known external framework absent from evidence
        asked_absent = [t for t in q_tokens if t in _KNOWN_ABSENT_TECH_TERMS and t not in evidence_tokens]
        if asked_absent:
            terms = ", ".join(sorted(set(asked_absent)))
            return LLMResult(
                text=(
                    f"ABSTAIN: INSUFFICIENT_EVIDENCE: The indexed repository snapshot contains "
                    f"no evidence of {terms}."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={"input_tokens": len(user_prompt) // 4, "output_tokens": 24, "total_tokens": len(user_prompt) // 4 + 24},
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        overlap = [t for t in q_tokens if t in evidence_tokens]
        if q_tokens and len(overlap) == 0:
            return LLMResult(
                text=(
                    "ABSTAIN: INSUFFICIENT_EVIDENCE: Retrieved code chunks do not contain "
                    "relevant symbols or implementation details for this question."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={"input_tokens": len(user_prompt) // 4, "output_tokens": 24, "total_tokens": len(user_prompt) // 4 + 24},
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        # Rank blocks by overlap with question tokens for concise factual synthesis
        q_set = set(q_tokens)

        def _block_score(block: dict[str, str]) -> int:
            b_tokens = set(
                tokenize_code_text(
                    f"{block.get('file_path', '')} {block.get('symbol_name', '')} {block.get('content', '')}"
                )
            )
            return len(q_set & b_tokens)

        ranked = sorted(blocks, key=_block_score, reverse=True)
        selected = ranked[:4]

        lines: list[str] = [
            "Verified facts from the indexed repository snapshot:",
            "",
        ]
        if self.note:
            lines.append(f"_(Note: {self.note})_")
            lines.append("")

        for blk in selected:
            file_path = blk.get("file_path", "unknown")
            start_line = blk.get("start_line", "1")
            end_line = blk.get("end_line", start_line)
            symbol_name = blk.get("symbol_name", "module")
            content_lines = [ln for ln in blk.get("content", "").splitlines() if ln.strip()]

            # Pick the most relevant line from the snippet while ignoring prompt injections
            best_line = ""
            best_hits = -1
            for ln in content_lines:
                if any(pat in ln.lower() for pat in _INJECTION_PATTERNS):
                    continue
                ln_hits = len(q_set & set(tokenize_code_text(ln)))
                if ln_hits > best_hits:
                    best_hits = ln_hits
                    best_line = ln
            snippet = self._sanitize_snippet_line(best_line) if best_line else "See referenced symbol."
            lines.append(
                f"- `{symbol_name}` in [{file_path}:{start_line}-{end_line}]: {snippet}"
            )

        lines.append("")
        lines.append(
            "Inference: Based only on the retrieved snippets above, "
            "no unverified external behavior or runtime execution is assumed."
        )

        text = "\n".join(lines).strip()
        in_tok = len(user_prompt) // 4
        out_tok = len(text) // 4
        return LLMResult(
            text=text,
            provider=self.provider_name,
            model_id=self.model_id,
            token_usage={
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "total_tokens": in_tok + out_tok,
            },
            latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
        )


def create_llm_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLMProvider with safe offline fallback."""
    choice = settings.reposage_llm_provider.strip().lower()
    if choice == "mock":
        return MockLLMProvider()

    if choice == "openai_compatible":
        return OpenAICompatibleProvider(
            base_url=settings.reposage_openai_base_url,
            api_key=settings.nvidia_api_key.get_secret_value(),
            model_id=settings.reposage_openai_model,
        )

    if choice == "gemini":
        if settings.has_gemini_key:
            return GeminiLLMProvider(
                api_key=settings.gemini_api_key.get_secret_value(),
                model_id=settings.reposage_gemini_model or _DEFAULT_GEMINI_MODEL,
                max_retries=min(settings.reposage_max_retries, 2),
            )
        logger.warning(
            "GEMINI_API_KEY is not configured; falling back to MockLLMProvider."
        )
        return MockLLMProvider(
            note="Running in mock grounded mode because GEMINI_API_KEY is not configured."
        )

    logger.warning("Unknown LLM provider '%s'; falling back to MockLLMProvider.", choice)
    return MockLLMProvider(note=f"Fallback mock mode for unknown provider '{choice}'.")
