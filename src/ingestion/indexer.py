"""Build Qdrant vector index and exact section catalog from current documents."""

from __future__ import annotations

import atexit
import json
import uuid
from pathlib import Path
from typing import Literal

from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

from src.config import Settings, get_settings
from src.ingestion.embedder import EmbeddingService, get_embedding_service
from src.ingestion.parser import ParsedDocument, load_current_documents


def create_qdrant_client(settings: Settings) -> QdrantClient:
    """Create a QdrantClient pointing at remote URL or local persistent storage."""
    if settings.qdrant_url:
        return QdrantClient(url=settings.qdrant_url)
    settings.qdrant_path.mkdir(parents=True, exist_ok=True)
    client = QdrantClient(path=str(settings.qdrant_path))
    atexit.register(client.close)
    return client


def _catalog_path(settings: Settings) -> Path:
    return settings.data_dir / "catalog.json"


def _save_catalog(docs: list[ParsedDocument], settings: Settings, chunk_mode: str) -> Path:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "chunk_mode": chunk_mode,
        "documents": [
            {
                "doc_id": doc.doc_id,
                "title": doc.title,
                "team": doc.team,
                "date": doc.date,
                "version": doc.version,
                "status": doc.status,
                "sections": [
                    {
                        "doc_id": sec.doc_id,
                        "title": sec.title,
                        "team": sec.team,
                        "date": sec.date,
                        "version": sec.version,
                        "status": sec.status,
                        "chapter": sec.chapter,
                        "subsection": sec.subsection,
                        "section": sec.section,
                        "section_id": sec.section_id,
                        "aliases": sec.aliases,
                        "text": sec.text,
                        "embedding_text": sec.embedding_text,
                        "chunk_index": sec.chunk_index,
                    }
                    for sec in doc.sections
                ],
            }
            for doc in docs
        ],
    }
    out = _catalog_path(settings)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return out


def index_documents(
    *,
    settings: Settings | None = None,
    embedder: EmbeddingService | None = None,
    client: QdrantClient | None = None,
    chunk_mode: Literal["chapter", "subsection"] | None = None,
    collection_name: str | None = None,
    save_catalog: bool = True,
) -> dict:
    """Parse, deduplicate, embed, and upsert all current documents into Qdrant."""
    cfg = settings or get_settings()
    emb = embedder or get_embedding_service()
    qdrant = client or create_qdrant_client(cfg)
    mode = chunk_mode or cfg.chunk_mode
    collection = collection_name or cfg.qdrant_collection

    current_docs, skipped_docs = load_current_documents(cfg.docs_dir, chunk_mode=mode)
    all_sections = [sec for doc in current_docs for sec in doc.sections]
    texts = [sec.embedding_text for sec in all_sections]
    vectors = emb.embed_texts(texts)

    if not vectors:
        raise RuntimeError(f"No indexable sections found in {cfg.docs_dir}")

    dim = len(vectors[0])
    if qdrant.collection_exists(collection):
        qdrant.delete_collection(collection)
    qdrant.create_collection(
        collection_name=collection,
        vectors_config=VectorParams(size=dim, distance=Distance.COSINE),
    )

    points: list[PointStruct] = []
    for sec, vec in zip(all_sections, vectors):
        point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{sec.doc_id}:{sec.version}:{sec.chunk_index}"))
        points.append(
            PointStruct(
                id=point_id,
                vector=vec,
                payload={
                    "doc_id": sec.doc_id,
                    "title": sec.title,
                    "team": sec.team,
                    "date": sec.date,
                    "version": sec.version,
                    "status": sec.status,
                    "chapter": sec.chapter,
                    "subsection": sec.subsection,
                    "section": sec.section,
                    "section_id": sec.section_id,
                    "text": sec.text,
                    "embedding_text": sec.embedding_text,
                    "chunk_index": sec.chunk_index,
                },
            )
        )

    batch_size = 64
    for i in range(0, len(points), batch_size):
        qdrant.upsert(collection_name=collection, points=points[i : i + batch_size])

    if save_catalog:
        _save_catalog(current_docs, cfg, mode)

    return {
        "chunk_mode": mode,
        "collection": collection,
        "indexed_documents": [f"{d.doc_id}@v{d.version}" for d in current_docs],
        "skipped_documents": [f"{d.doc_id}@v{d.version} ({d.status})" for d in skipped_docs],
        "total_chunks": len(points),
    }
