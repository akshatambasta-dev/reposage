"""Retrieval, embeddings, vector storage, hybrid fusion, and RAG prompt utilities."""

from app.retrieval.embeddings import (
    EmbeddingProvider,
    HashEmbeddingProvider,
    SentenceTransformerEmbedder,
    create_embedding_provider,
)
from app.retrieval.hybrid import HybridRetriever, reciprocal_rank_fusion
from app.retrieval.rag import (
    SYSTEM_INSTRUCTION,
    CitationValidator,
    build_evidence_prompt,
    detect_abstention,
)
from app.retrieval.vector_store import QdrantVectorStore

__all__ = [
    "CitationValidator",
    "EmbeddingProvider",
    "HashEmbeddingProvider",
    "HybridRetriever",
    "QdrantVectorStore",
    "SYSTEM_INSTRUCTION",
    "SentenceTransformerEmbedder",
    "build_evidence_prompt",
    "create_embedding_provider",
    "detect_abstention",
    "reciprocal_rank_fusion",
]
