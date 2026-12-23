"""Embedding provider abstractions with SentenceTransformers and deterministic hash fallback."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from abc import ABC, abstractmethod
from typing import Any

from app.config.settings import Settings

logger = logging.getLogger(__name__)

_CAMEL_BOUNDARY_RE = re.compile(r"([a-z0-9])([A-Z])")
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def tokenize_code_text(text: str) -> list[str]:
    """Split code and prose into normalized lowercase tokens (camelCase & snake_case aware)."""
    if not text:
        return []
    expanded = _CAMEL_BOUNDARY_RE.sub(r"\1 \2", text.replace("_", " ").replace("-", " "))
    raw_tokens = _TOKEN_RE.findall(expanded.lower())
    return [tok for tok in raw_tokens if len(tok) >= 2]


class EmbeddingProvider(ABC):
    """Abstract interface for embedding repository chunks and queries."""

    model_id: str
    dimension: int

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        """Embed a batch of documents and return L2-normalized vectors."""

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string."""
        vectors = self.embed_texts([text])
        return vectors[0] if vectors else [0.0] * self.dimension


class HashEmbeddingProvider(EmbeddingProvider):
    """Deterministic feature-hashing embedder for fast offline indexing and tests.

    Combines unigram identifier tokens (camelCase/snake_case split), adjacent bigrams,
    and character 3-grams using signed hashing (Weinberger et al., 2009) followed by
    L2 normalization so cosine similarity captures lexical & subword overlap.
    """

    def __init__(self, dimension: int = 384) -> None:
        if dimension < 16:
            raise ValueError("HashEmbeddingProvider dimension must be >= 16")
        self.dimension = int(dimension)
        self.model_id = f"hash-embed-{self.dimension}"

    def _add_feature(self, vec: list[float], feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, byteorder="little", signed=False)
        bucket = val % self.dimension
        sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
        vec[bucket] += sign * weight

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dimension
        tokens = tokenize_code_text(text)
        if not tokens:
            return vec

        for tok in tokens:
            self._add_feature(vec, f"t:{tok}", 2.0)
            if len(tok) >= 3:
                for i in range(len(tok) - 2):
                    self._add_feature(vec, f"c3:{tok[i : i + 3]}", 0.35)

        for i in range(len(tokens) - 1):
            self._add_feature(vec, f"b:{tokens[i]}_{tokens[i + 1]}", 0.75)

        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0.0:
            inv = 1.0 / norm
            return [x * inv for x in vec]
        return vec

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]


class SentenceTransformerEmbedder(EmbeddingProvider):
    """Lazy-loading local SentenceTransformers embedding provider."""

    def __init__(
        self,
        model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        dimension: int = 384,
    ) -> None:
        self.model_id = model_name
        self.dimension = int(dimension)
        self._model: object | None = None
        self._lock = threading.Lock()

    def _ensure_model(self) -> object:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                from sentence_transformers import SentenceTransformer

                logger.info("Loading SentenceTransformer model: %s", self.model_id)
                model = SentenceTransformer(self.model_id)
                dim = model.get_sentence_embedding_dimension()
                if isinstance(dim, int) and dim > 0:
                    self.dimension = dim
                self._model = model
        return self._model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._ensure_model()
        raw = model.encode(  # type: ignore[attr-defined]
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        vectors: list[list[float]] = []
        for row in raw:
            vec = [float(x) for x in row]
            norm = math.sqrt(sum(x * x for x in vec))
            if norm > 0.0 and abs(norm - 1.0) > 1e-3:
                inv = 1.0 / norm
                vec = [x * inv for x in vec]
            vectors.append(vec)
        return vectors


def _l2_normalize(vec: list[float]) -> list[float]:
    """L2-normalize a vector to unit length."""
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0.0:
        inv = 1.0 / norm
        return [x * inv for x in vec]
    return vec


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Gemini API embedding provider using the official google-genai SDK.

    Uses ``RETRIEVAL_DOCUMENT`` for indexing batches (chunked up to 64 strings)
    and ``CODE_RETRIEVAL_QUERY`` for search queries. Vectors truncated below
    3072 dimensions are manually L2-normalized per Gemini Embeddings guidance.
    """

    _BATCH_SIZE = 64
    _FULL_DIM = 3072

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gemini-embedding-001",
        dimension: int = 768,
        _client: Any | None = None,
    ) -> None:
        clean_key = (api_key or "").strip()
        if not clean_key:
            raise ValueError("GeminiEmbeddingProvider requires a non-empty api_key.")
        if int(dimension) < 1:
            raise ValueError("GeminiEmbeddingProvider dimension must be >= 1.")
        self._api_key = clean_key
        self.model_id = model_name
        self.dimension = int(dimension)
        self._client: Any | None = _client
        self._lock = threading.Lock()

    def _ensure_client(self) -> Any:
        if self._client is not None:
            return self._client
        with self._lock:
            if self._client is None:
                from google import genai

                self._client = genai.Client(api_key=self._api_key)
        return self._client

    def _embed_batch(self, texts: list[str], *, task_type: str) -> list[list[float]]:
        from google.genai import types

        client = self._ensure_client()
        response = client.models.embed_content(
            model=self.model_id,
            contents=texts,
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self.dimension,
            ),
        )
        embeddings = list(getattr(response, "embeddings", None) or [])
        if len(embeddings) != len(texts):
            raise RuntimeError(
                f"Gemini embedding model '{self.model_id}' returned "
                f"{len(embeddings)} vectors for {len(texts)} input(s)."
            )
        vectors: list[list[float]] = []
        for emb in embeddings:
            raw_values = getattr(emb, "values", None) or []
            vec = [float(x) for x in raw_values]
            if len(vec) < self._FULL_DIM:
                vec = _l2_normalize(vec)
            vectors.append(vec)
        return vectors

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        all_vectors: list[list[float]] = []
        for start in range(0, len(texts), self._BATCH_SIZE):
            batch = texts[start : start + self._BATCH_SIZE]
            all_vectors.extend(self._embed_batch(batch, task_type="RETRIEVAL_DOCUMENT"))
        return all_vectors

    def embed_query(self, text: str) -> list[float]:
        if not text:
            return [0.0] * self.dimension
        vectors = self._embed_batch([text], task_type="CODE_RETRIEVAL_QUERY")
        return vectors[0] if vectors else [0.0] * self.dimension


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Create the configured embedding provider from Settings."""
    provider = settings.reposage_embedding_provider.strip().lower()
    if provider == "gemini":
        if settings.has_gemini_key:
            return GeminiEmbeddingProvider(
                api_key=settings.gemini_api_key.get_secret_value(),
                model_name=settings.reposage_gemini_embedding_model,
                dimension=settings.reposage_embedding_dim,
            )
        logger.warning(
            "GEMINI_API_KEY is not configured for Gemini embeddings; "
            "falling back to HashEmbeddingProvider."
        )
        return HashEmbeddingProvider(dimension=settings.reposage_embedding_dim)
    if provider == "hash":
        return HashEmbeddingProvider(dimension=settings.reposage_embedding_dim)
    if provider == "sentence_transformers":
        return SentenceTransformerEmbedder(
            model_name=settings.reposage_embedding_model,
            dimension=settings.reposage_embedding_dim,
        )
    logger.warning(
        "Unknown embedding provider '%s'; falling back to HashEmbeddingProvider.",
        settings.reposage_embedding_provider,
    )
    return HashEmbeddingProvider(dimension=settings.reposage_embedding_dim)
