"""Embedding provider abstractions with SentenceTransformers and deterministic hash fallback."""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from abc import ABC, abstractmethod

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


def create_embedding_provider(settings: Settings) -> EmbeddingProvider:
    """Create the configured embedding provider from Settings."""
    provider = settings.reposage_embedding_provider.strip().lower()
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
