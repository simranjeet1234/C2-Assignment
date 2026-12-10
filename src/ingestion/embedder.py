"""Local FastEmbed embedding and CrossEncoder reranking wrappers."""

from __future__ import annotations

from functools import lru_cache
from typing import Sequence

from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder

from src.config import get_settings


class EmbeddingService:
    """Lazy-loaded dense embedding and cross-encoder reranking service."""

    def __init__(self, embedding_model: str, reranker_model: str) -> None:
        self.embedding_model_name = embedding_model
        self.reranker_model_name = reranker_model
        self._embedder: TextEmbedding | None = None
        self._reranker: TextCrossEncoder | None = None

    @property
    def embedder(self) -> TextEmbedding:
        if self._embedder is None:
            self._embedder = TextEmbedding(model_name=self.embedding_model_name)
        return self._embedder

    @property
    def reranker(self) -> TextCrossEncoder:
        if self._reranker is None:
            self._reranker = TextCrossEncoder(model_name=self.reranker_model_name)
        return self._reranker

    def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of texts into float vectors."""
        if not texts:
            return []
        return [vec.tolist() for vec in self.embedder.embed(list(texts))]

    def embed_query(self, query: str) -> list[float]:
        """Embed a single query string."""
        return next(iter(self.embedder.query_embed(query))).tolist()

    def rerank(self, query: str, documents: Sequence[str]) -> list[float]:
        """Score query-document pairs using a cross-encoder."""
        if not documents:
            return []
        return [float(score) for score in self.reranker.rerank(query, list(documents))]


@lru_cache(maxsize=1)
def get_embedding_service() -> EmbeddingService:
    """Return cached embedding and reranking service."""
    settings = get_settings()
    return EmbeddingService(
        embedding_model=settings.embedding_model,
        reranker_model=settings.reranker_model,
    )
