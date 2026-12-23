"""Qdrant vector store wrapper (cloud, local, or in-memory) with strict repository/commit filtering."""

from __future__ import annotations

import logging
import threading
import uuid
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PointStruct,
    VectorParams,
)

from app.models.schemas import CodeChunkOut
from app.retrieval.embeddings import EmbeddingProvider

logger = logging.getLogger(__name__)

COLLECTION_NAME = "reposage_chunks"


def chunk_point_id(chunk_id: str) -> str:
    """Derive a deterministic UUID string for a Qdrant point from chunk_id."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"reposage:{chunk_id}"))


def build_embedding_text(chunk: CodeChunkOut) -> str:
    """Construct the canonical text embedded for a code chunk."""
    return f"{chunk.file_path} {chunk.symbol_name} {chunk.symbol_type}\n{chunk.content}"


class VectorStore(ABC):
    """Abstract interface for vector storage scoped to (repository_id, commit_sha)."""

    mode: str

    @abstractmethod
    def upsert_chunks(self, chunks: list[CodeChunkOut]) -> int:
        """Embed and upsert chunks. Returns count of upserted points."""

    @abstractmethod
    def search(
        self,
        query: str,
        *,
        repository_id: str,
        commit_sha: str,
        limit: int = 12,
    ) -> list[tuple[str, float]]:
        """Run similarity search strictly scoped to (repository_id, commit_sha)."""

    @abstractmethod
    def ping(self) -> bool:
        """Return True if the vector store backend is reachable."""

    @abstractmethod
    def close(self) -> None:
        """Close underlying client resources."""


class QdrantVectorStore(VectorStore):
    """Cloud, local, or in-memory Qdrant store enforcing (repository_id, commit_sha) isolation."""

    def __init__(
        self,
        *,
        embedder: EmbeddingProvider,
        path: str = "data/qdrant_storage",
        url: str | None = None,
        api_key: str | None = None,
        collection_name: str = COLLECTION_NAME,
    ) -> None:
        self.embedder = embedder
        self.path = path
        self.url = url
        self.collection_name = collection_name
        self._lock = threading.RLock()

        if url and url.strip():
            self.mode = "cloud"
            clean_url = url.strip()
            clean_api_key = (api_key.strip() if api_key else None) or None
            self._client = QdrantClient(url=clean_url, api_key=clean_api_key)
        elif path == ":memory:":
            self.mode = "memory"
            self._client = QdrantClient(location=":memory:")
        else:
            self.mode = "local"
            Path(path).mkdir(parents=True, exist_ok=True)
            self._client = QdrantClient(path=path)

        self._ensure_collection()

    def _ensure_collection(self) -> None:
        with self._lock:
            existing = {c.name for c in self._client.get_collections().collections}
            if self.collection_name not in existing:
                self._client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=VectorParams(
                        size=self.embedder.dimension,
                        distance=Distance.COSINE,
                    ),
                )
                return

            # Validate dimension compatibility if collection already exists
            info = self._client.get_collection(self.collection_name)
            config = getattr(info, "config", None)
            params = getattr(config, "params", None)
            vectors_cfg = getattr(params, "vectors", None)
            existing_size = getattr(vectors_cfg, "size", None)
            if isinstance(existing_size, int) and existing_size != self.embedder.dimension:
                logger.warning(
                    "Qdrant collection '%s' has dim=%d but embedder uses dim=%d; recreating.",
                    self.collection_name,
                    existing_size,
                    self.embedder.dimension,
                )
                self._client.delete_collection(self.collection_name)
                self._client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=VectorParams(
                        size=self.embedder.dimension,
                        distance=Distance.COSINE,
                    ),
                )

    def upsert_chunks(self, chunks: list[CodeChunkOut]) -> int:
        """Embed and upsert chunks into Qdrant. Returns count of upserted points."""
        if not chunks:
            return 0
        texts = [build_embedding_text(c) for c in chunks]
        vectors = self.embedder.embed_texts(texts)

        # Ensure collection matches actual embedding size (e.g. after lazy model load)
        if vectors and len(vectors[0]) != self.embedder.dimension:
            self.embedder.dimension = len(vectors[0])
            self._ensure_collection()

        points: list[PointStruct] = []
        for chunk, vec in zip(chunks, vectors, strict=True):
            payload: dict[str, Any] = {
                "chunk_id": chunk.chunk_id,
                "repository_id": chunk.repository_id,
                "snapshot_id": chunk.snapshot_id,
                "commit_sha": chunk.commit_sha,
                "file_path": chunk.file_path,
                "symbol_name": chunk.symbol_name,
                "symbol_type": chunk.symbol_type,
                "language": chunk.language,
                "start_line": chunk.start_line,
                "end_line": chunk.end_line,
            }
            points.append(
                PointStruct(
                    id=chunk_point_id(chunk.chunk_id),
                    vector=vec,
                    payload=payload,
                )
            )

        with self._lock:
            self._client.upsert(
                collection_name=self.collection_name,
                points=points,
                wait=True,
            )
        return len(points)

    def search(
        self,
        query: str,
        *,
        repository_id: str,
        commit_sha: str,
        limit: int = 12,
    ) -> list[tuple[str, float]]:
        """Run cosine similarity search strictly scoped to (repository_id, commit_sha)."""
        if not query.strip() or limit <= 0:
            return []

        query_vec = self.embedder.embed_query(query)
        q_filter = Filter(
            must=[
                FieldCondition(key="repository_id", match=MatchValue(value=repository_id)),
                FieldCondition(key="commit_sha", match=MatchValue(value=commit_sha)),
            ]
        )

        with self._lock:
            if hasattr(self._client, "query_points"):
                response = self._client.query_points(
                    collection_name=self.collection_name,
                    query=query_vec,
                    query_filter=q_filter,
                    limit=limit,
                    with_payload=True,
                )
                hits = list(getattr(response, "points", []))
            else:
                hits = list(
                    self._client.search(  # type: ignore[attr-defined]
                        collection_name=self.collection_name,
                        query_vector=query_vec,
                        query_filter=q_filter,
                        limit=limit,
                        with_payload=True,
                    )
                )

        results: list[tuple[str, float]] = []
        for hit in hits:
            payload = getattr(hit, "payload", None) or {}
            cid = payload.get("chunk_id")
            if not cid:
                continue
            # Double-check metadata match as defense-in-depth
            if (
                payload.get("repository_id") != repository_id
                or payload.get("commit_sha") != commit_sha
            ):
                continue
            score = float(getattr(hit, "score", 0.0) or 0.0)
            results.append((str(cid), score))
        return results

    def ping(self) -> bool:
        try:
            with self._lock:
                self._client.get_collections()
            return True
        except Exception:
            return False

    def close(self) -> None:
        with self._lock:
            try:
                self._client.close()
            except Exception:
                pass
