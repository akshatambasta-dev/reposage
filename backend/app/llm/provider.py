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
_DEFAULT_GEMINI_FALLBACKS: tuple[str, ...] = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
_EVIDENCE_BLOCK_RE = re.compile(
    r'<untrusted_repository_evidence\s+([^>]+)>(.*?)</untrusted_repository_evidence>',
    re.DOTALL | re.IGNORECASE,
)
_QUERY_TYPE_RE = re.compile(r"^Query Type:\s*(\S+)", re.MULTILINE | re.IGNORECASE)
_REL_BLOCK_RE = re.compile(
    r"<code_graph_relationships>(.*?)</code_graph_relationships>",
    re.DOTALL | re.IGNORECASE,
)
_SYNTHETIC_HEADER_RE = re.compile(
    r"^(?:#|//|/\*|<!--)\s*File:\s*[^\n]+$",
    re.IGNORECASE,
)
_DEF_SIG_RE = re.compile(
    r"^(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:def|class|function|interface|type)\s+([A-Za-z_][A-Za-z0-9_]*)",
)
_CONST_FN_RE = re.compile(
    r"^(?:export\s+)?(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=",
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
    "codebase",
    "repo",
    "repository",
    "project",
    "app",
    "application",
    "software",
    "system",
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
    "simple",
    "simply",
    "easy",
    "plain",
    "english",
    "words",
    "terms",
    "understand",
    "please",
    "brief",
    "briefly",
    "basically",
    "overall",
    "purpose",
    "main",
    "give",
    "summary",
    "summarize",
    "overview",
    "work",
    "works",
    "working",
    "do",
    "did",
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
    """Google Gemini adapter using the official `google-genai` SDK with model failover."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model_id: str = _DEFAULT_GEMINI_MODEL,
        fallback_models: tuple[str, ...] | list[str] = _DEFAULT_GEMINI_FALLBACKS,
        max_retries: int = 2,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("Gemini API key is required for GeminiLLMProvider.")
        self._api_key = api_key.strip()
        self.model_id = (model_id or _DEFAULT_GEMINI_MODEL).strip()
        dedup_fallbacks: list[str] = []
        for m in fallback_models:
            clean = m.strip()
            if clean and clean != self.model_id and clean not in dedup_fallbacks:
                dedup_fallbacks.append(clean)
        self.candidate_models: list[str] = [self.model_id, *dedup_fallbacks]
        self.max_retries = max(0, min(max_retries, 3))
        self._client: Any | None = None

    def _get_client(self, timeout_s: float) -> Any:
        from google import genai

        per_call = max(5.0, min(timeout_s, 25.0))
        timeout_ms = int(per_call * 1000)
        # Disable hidden SDK retries so failover to healthy Gemini models happens fast.
        for http_opts in (
            {"timeout": timeout_ms, "retry_options": {"attempts": 1}},
            {"timeout": timeout_ms},
        ):
            try:
                return genai.Client(api_key=self._api_key, http_options=http_opts)
            except (TypeError, ValueError):
                continue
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
    def _is_failover_error(exc: Exception) -> bool:
        msg = f"{type(exc).__name__} {exc}".lower()
        return any(
            marker in msg
            for marker in (
                "429",
                "503",
                "502",
                "504",
                "service_unavailable",
                "too_many_requests",
                "rate limit",
                "quota",
                "high demand",
                "overloaded",
                "timeout",
                "temporarily",
                "readtimeout",
                "connecttimeout",
            )
        )

    def _call_single_model(
        self,
        client: Any,
        model_id: str,
        system_instruction: str,
        user_prompt: str,
        temperature: float,
        per_call_s: float,
    ) -> tuple[str, dict[str, int]]:
        text = ""
        usage: dict[str, int] = {}

        if hasattr(client, "interactions") and hasattr(client.interactions, "create"):
            interaction = None
            interactions_unavailable = False
            try:
                interaction = client.interactions.create(
                    model=model_id,
                    input=user_prompt,
                    system_instruction=system_instruction,
                    generation_config={"temperature": temperature},
                    store=False,
                    timeout=per_call_s,
                )
            except TypeError:
                try:
                    interaction = client.interactions.create(
                        model=model_id,
                        input=user_prompt,
                        system_instruction=system_instruction,
                        store=False,
                    )
                except (AttributeError, TypeError):
                    interactions_unavailable = True
            except AttributeError:
                interactions_unavailable = True

            if interaction is not None:
                text = (getattr(interaction, "output_text", None) or "").strip()
                usage = self._extract_usage(interaction)
                if text:
                    return text, usage
            if not interactions_unavailable and not hasattr(client, "models"):
                return text, usage

        if hasattr(client, "models") and hasattr(client.models, "generate_content"):
            from google.genai import types

            response = client.models.generate_content(
                model=model_id,
                contents=user_prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=temperature,
                ),
            )
            text = (getattr(response, "text", None) or "").strip()
            usage = self._extract_usage(response)

        return text, usage

    def generate(
        self,
        system_instruction: str,
        user_prompt: str,
        *,
        temperature: float = 0.1,
        timeout_s: float = 45.0,
    ) -> LLMResult:
        start = time.perf_counter()
        per_call_s = max(5.0, min(timeout_s, 25.0))
        client = self._get_client(per_call_s)
        last_error: Exception | None = None
        attempted_models: list[str] = []

        for model_idx, candidate_model in enumerate(self.candidate_models):
            is_last_model = model_idx == len(self.candidate_models) - 1
            attempts_for_model = 1 + (min(1, self.max_retries) if is_last_model else 0)
            for attempt in range(attempts_for_model):
                attempted_models.append(candidate_model)
                try:
                    text, usage = self._call_single_model(
                        client,
                        candidate_model,
                        system_instruction,
                        user_prompt,
                        temperature,
                        per_call_s,
                    )
                    if not text:
                        raise RuntimeError("Empty response text returned by Gemini model.")
                    latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                    return LLMResult(
                        text=text,
                        provider=self.provider_name,
                        model_id=candidate_model,
                        token_usage=usage,
                        latency_ms=latency_ms,
                    )
                except Exception as exc:
                    last_error = exc
                    logger.warning(
                        "Gemini call failed for model=%s (%s); %s",
                        candidate_model,
                        type(exc).__name__,
                        "failing over to next model"
                        if not is_last_model and self._is_failover_error(exc)
                        else "stopping attempts for this model",
                    )
                    if is_last_model and attempt < attempts_for_model - 1 and self._is_failover_error(exc):
                        time.sleep(0.4)
                        continue
                    if not is_last_model and self._is_failover_error(exc):
                        break
                    raise RuntimeError(
                        f"Gemini generation failed on {candidate_model}: {type(exc).__name__}"
                    ) from exc

        raise RuntimeError(
            f"Gemini generation failed across models {attempted_models}: "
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

    @staticmethod
    def _extract_query_type(user_prompt: str) -> str:
        match = _QUERY_TYPE_RE.search(user_prompt)
        return match.group(1).strip().lower() if match else "code_search"

    @staticmethod
    def _extract_relationships(user_prompt: str) -> list[str]:
        match = _REL_BLOCK_RE.search(user_prompt)
        if not match:
            return []
        return [ln.strip() for ln in match.group(1).splitlines() if ln.strip()]

    @staticmethod
    def _format_relationship_plain(raw_line: str) -> str:
        if raw_line.startswith("Repository structure:"):
            return raw_line
        if raw_line.startswith("IMPORT "):
            rest = raw_line[len("IMPORT ") :]
            return f"File imports `{rest.replace(' -> ', '` → `')}`."
        if raw_line.startswith("CALLS "):
            rest = raw_line[len("CALLS ") :]
            return f"Calls `{rest.replace(' -> ', '` → `')}`."
        if raw_line.startswith("TESTS "):
            rest = raw_line[len("TESTS ") :]
            return f"Tested by `{rest.replace(' -> ', '` checking `')}`."
        if raw_line.startswith("REFERENCES "):
            rest = raw_line[len("REFERENCES ") :]
            return f"References `{rest.replace(' -> ', '` → `')}`."
        return raw_line

    @classmethod
    def _summarize_block_plain_english(
        cls,
        block: dict[str, str],
        q_set: set[str],
    ) -> str:
        file_path = block.get("file_path", "unknown")
        symbol_name = (block.get("symbol_name") or "").strip()
        symbol_type = (block.get("symbol_type") or "").strip().lower()
        is_markdown = file_path.lower().endswith((".md", ".rst", ".txt"))

        raw_lines = [
            ln.strip()
            for ln in block.get("content", "").splitlines()
            if ln.strip() and not _SYNTHETIC_HEADER_RE.match(ln.strip())
        ]
        safe_lines = [
            ln for ln in raw_lines if not any(pat in ln.lower() for pat in _INJECTION_PATTERNS)
        ]

        if not safe_lines:
            if symbol_name and symbol_type not in ("module", "file", "section"):
                return f"Defines `{symbol_name}` ({symbol_type})."
            return "Contains relevant project configuration or code."

        if is_markdown:
            # Prefer readable prose lines over raw headings or markdown dividers.
            prose: list[str] = []
            for ln in safe_lines:
                cleaned = re.sub(r"^#+\s*", "", ln)
                cleaned = re.sub(r"^[-*]\s+", "", cleaned).strip()
                if not cleaned or set(cleaned) <= set("-=_*|"):
                    continue
                if cleaned.startswith("```"):
                    continue
                prose.append(cleaned)
            # Pick highest-overlap prose line, falling back to first non-empty prose line.
            best = ""
            best_hits = -1
            for ln in prose:
                hits = len(q_set & set(tokenize_code_text(ln)))
                if hits > best_hits:
                    best_hits = hits
                    best = ln
            chosen = best or (prose[0] if prose else safe_lines[0])
            return cls._sanitize_snippet_line(chosen)

        # For code files, prefer docstring / leading comment, else a clean line matching query tokens.
        doc_line = ""
        for idx, ln in enumerate(safe_lines[:8]):
            stripped = ln.strip()
            if stripped.startswith(('"""', "'''")):
                doc_text = stripped.strip("\"' ")
                if doc_text:
                    doc_line = doc_text
                    break
                if idx + 1 < len(safe_lines):
                    doc_line = safe_lines[idx + 1].strip().strip("\"' ")
                    break
            if stripped.startswith(("#", "//")) and not stripped.startswith("#!"):
                comment = stripped.lstrip("#/ ").strip()
                if len(comment) >= 12:
                    doc_line = comment
                    break

        best_code = ""
        best_hits = 0
        for ln in safe_lines:
            hits = len(q_set & set(tokenize_code_text(ln)))
            if hits > best_hits:
                best_hits = hits
                best_code = ln

        def _describe_symbol_kind() -> str:
            if symbol_name and symbol_type in ("function", "method", "class", "interface", "type"):
                return f"Defines the `{symbol_name}` {symbol_type}"
            for ln in safe_lines[:4]:
                m = _DEF_SIG_RE.match(ln)
                if m:
                    return f"Defines `{m.group(1)}`"
                m2 = _CONST_FN_RE.match(ln)
                if m2:
                    return f"Sets up `{m2.group(1)}`"
            return f"Part of `{file_path}`"

        prefix = _describe_symbol_kind()
        detail = doc_line or (best_code if best_code and best_code != prefix else "")
        if detail:
            detail_clean = cls._sanitize_snippet_line(detail)
            if detail_clean and detail_clean.lower() not in prefix.lower():
                return f"{prefix} — {detail_clean}"
        return f"{prefix}."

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
        query_type = self._extract_query_type(user_prompt)
        rel_lines = self._extract_relationships(user_prompt)
        blocks = self._parse_evidence(user_prompt)

        if not blocks:
            return LLMResult(
                text=(
                    "ABSTAIN: INSUFFICIENT_EVIDENCE: I could not find any matching code or docs "
                    "in this repository snapshot to answer your question safely."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={
                    "input_tokens": len(user_prompt) // 4,
                    "output_tokens": 24,
                    "total_tokens": len(user_prompt) // 4 + 24,
                },
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        q_raw_words = set(re.findall(r"[a-z0-9]+", question.lower()))
        q_tokens = [t for t in tokenize_code_text(question) if t not in _STOP_WORDS]
        combined_text = " ".join(
            f"{b.get('file_path', '')} {b.get('symbol_name', '')} {b.get('content', '')}"
            for b in blocks
        )
        evidence_tokens = set(tokenize_code_text(combined_text)) | set(
            re.findall(r"[a-z0-9]+", combined_text.lower())
        )

        # Abstain if the question explicitly asks about a well-known external framework absent from evidence
        asked_absent = [
            t
            for t in (set(q_tokens) | q_raw_words)
            if t in _KNOWN_ABSENT_TECH_TERMS and t not in evidence_tokens
        ]
        if asked_absent:
            terms = ", ".join(sorted(set(asked_absent)))
            return LLMResult(
                text=(
                    f"ABSTAIN: INSUFFICIENT_EVIDENCE: This repository snapshot does not appear "
                    f"to use or configure {terms}, so I cannot answer that based on the code."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={
                    "input_tokens": len(user_prompt) // 4,
                    "output_tokens": 24,
                    "total_tokens": len(user_prompt) // 4 + 24,
                },
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        overlap = [t for t in q_tokens if t in evidence_tokens]
        if q_tokens and len(overlap) == 0 and query_type not in ("overview", "documentation"):
            return LLMResult(
                text=(
                    "ABSTAIN: INSUFFICIENT_EVIDENCE: The code sections I searched do not match "
                    "what you asked about, so I cannot give a reliable answer without guessing."
                ),
                provider=self.provider_name,
                model_id=self.model_id,
                token_usage={
                    "input_tokens": len(user_prompt) // 4,
                    "output_tokens": 24,
                    "total_tokens": len(user_prompt) // 4 + 24,
                },
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
            )

        # Rank blocks by overlap with question tokens (prioritizing README for overview/docs)
        q_set = set(q_tokens)

        def _block_score(block: dict[str, str]) -> tuple[int, int]:
            fp = block.get("file_path", "").lower()
            is_doc_boost = 1 if (query_type in ("overview", "documentation") and fp.endswith("readme.md")) else 0
            b_tokens = set(
                tokenize_code_text(
                    f"{fp} {block.get('symbol_name', '')} {block.get('content', '')}"
                )
            )
            return (is_doc_boost, len(q_set & b_tokens))

        ranked = sorted(blocks, key=_block_score, reverse=True)
        selected = ranked[:4]
        unique_files = list(dict.fromkeys(b.get("file_path", "unknown") for b in selected))
        file_list_str = ", ".join(f"`{fp}`" for fp in unique_files[:3])

        if query_type in ("overview", "documentation"):
            lead = (
                f"Here is a simple overview of this repository based on its docs and core files ({file_list_str})."
            )
        elif query_type == "execution_flow":
            lead = (
                f"This flow passes through {file_list_str} in the steps listed below."
            )
        elif query_type == "impact_analysis":
            lead = (
                f"Changing this code would mainly involve {file_list_str} and the connected parts listed below."
            )
        elif query_type == "debugging_hypothesis":
            lead = (
                f"To investigate this issue, start by checking {file_list_str} where the relevant logic lives."
            )
        else:
            lead = (
                f"I found the most relevant implementation in {file_list_str}."
            )

        lines: list[str] = [
            "**Short Answer**",
            lead,
            "",
        ]
        if self.note:
            lines.append(f"_(Note: {self.note})_")
            lines.append("")

        lines.append("**Where to Look**")
        for blk in selected:
            file_path = blk.get("file_path", "unknown")
            start_line = blk.get("start_line", "1")
            end_line = blk.get("end_line", start_line)
            summary = self._summarize_block_plain_english(blk, q_set)
            lines.append(f"- {summary} [{file_path}:{start_line}-{end_line}]")

        if rel_lines:
            lines.append("")
            lines.append("**How Pieces Connect**")
            for rel in rel_lines[:4]:
                lines.append(f"- {self._format_relationship_plain(rel)}")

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
                fallback_models=settings.gemini_fallback_models_list or _DEFAULT_GEMINI_FALLBACKS,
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
