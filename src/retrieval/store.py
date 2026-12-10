"""RBAC-enforced hybrid retrieval (Qdrant dense + BM25 lexical + CrossEncoder rerank) and exact section store."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from qdrant_client.models import FieldCondition, Filter, MatchAny, MatchValue
from rank_bm25 import BM25Okapi

from src.config import GENERIC_NOT_FOUND, PUBLIC_TEAM_TAG, Settings, get_settings
from src.ingestion.embedder import EmbeddingService, get_embedding_service
from src.ingestion.indexer import create_qdrant_client, index_documents
from src.ingestion.parser import slugify


def allowed_teams_for(user_team: str) -> list[str]:
    """Return allowed document team tags for a server-resolved user team."""
    team = (user_team or "").strip().lower()
    if team in {"hr", "finance"}:
        return [team, PUBLIC_TEAM_TAG]
    return [PUBLIC_TEAM_TAG]


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", text.lower())


@dataclass
class RetrievedChunk:
    """A single retrieved and reranked document chunk."""

    doc_id: str
    title: str
    team: str
    date: str
    version: str
    chapter: str
    subsection: str
    section: str
    section_id: str
    text: str
    vector_score: float
    rerank_score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "title": self.title,
            "team": self.team,
            "date": self.date,
            "version": self.version,
            "chapter": self.chapter,
            "subsection": self.subsection,
            "section": self.section,
            "section_id": self.section_id,
            "text": self.text,
            "vector_score": round(self.vector_score, 4),
            "rerank_score": round(self.rerank_score, 4),
        }


class KnowledgeStore:
    """Server-side RBAC-enforced retrieval and catalog store."""

    def __init__(
        self,
        *,
        settings: Settings | None = None,
        embedder: EmbeddingService | None = None,
        qdrant: QdrantClient | None = None,
        collection_name: str | None = None,
        catalog_path: Path | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.embedder = embedder or get_embedding_service()
        self.qdrant = qdrant or create_qdrant_client(self.settings)
        self.collection_name = collection_name or self.settings.qdrant_collection
        self.catalog_path = catalog_path or (self.settings.data_dir / "catalog.json")
        self._catalog: dict[str, Any] | None = None

    def ensure_ready(self) -> None:
        """Index documents automatically if the collection or catalog is missing."""
        has_collection = self.qdrant.collection_exists(self.collection_name)
        has_catalog = self.catalog_path.exists()
        if not has_collection or not has_catalog:
            index_documents(
                settings=self.settings,
                embedder=self.embedder,
                client=self.qdrant,
                collection_name=self.collection_name,
            )
            self._catalog = None

    def reload_catalog(self) -> None:
        """Clear cached catalog so it is reloaded from disk."""
        self._catalog = None

    @property
    def catalog(self) -> dict[str, Any]:
        if self._catalog is None:
            self.ensure_ready()
            self._catalog = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        return self._catalog

    def _bm25_candidates(
        self,
        query: str,
        allowed: set[str],
        limit: int,
    ) -> list[dict[str, Any]]:
        """Run lexical BM25 only across sections whose team is in `allowed`."""
        allowed_sections: list[dict[str, Any]] = []
        for doc in self.catalog.get("documents", []):
            if doc["team"] in allowed and doc.get("status") == "current":
                allowed_sections.extend(doc.get("sections", []))

        if not allowed_sections:
            return []

        corpus_tokens = [_tokenize(sec["embedding_text"]) for sec in allowed_sections]
        bm25 = BM25Okapi(corpus_tokens)
        scores = bm25.get_scores(_tokenize(query))
        ranked = sorted(
            zip(allowed_sections, scores),
            key=lambda item: float(item[1]),
            reverse=True,
        )
        results: list[dict[str, Any]] = []
        for sec, score in ranked[:limit]:
            if float(score) <= 0.0:
                continue
            item = dict(sec)
            item["vector_score"] = 0.0
            results.append(item)
        return results

    def search(
        self,
        query: str,
        user_team: str,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        """Search and rerank chunks strictly filtered to the caller's allowed teams."""
        self.ensure_ready()
        k = top_k or self.settings.rerank_top_k
        allowed = allowed_teams_for(user_team)
        allowed_set = set(allowed)

        query_filter = Filter(
            must=[
                FieldCondition(key="team", match=MatchAny(any=allowed)),
                FieldCondition(key="status", match=MatchValue(value="current")),
            ]
        )

        query_vec = self.embedder.embed_query(query)
        response = self.qdrant.query_points(
            collection_name=self.collection_name,
            query=query_vec,
            query_filter=query_filter,
            limit=self.settings.retrieval_candidates,
            with_payload=True,
        )

        candidates_by_key: dict[tuple[str, int], dict[str, Any]] = {}
        for pt in response.points:
            payload = dict(pt.payload or {})
            # Defense in depth: verify server-side team constraint even after Qdrant filter.
            if payload.get("team") not in allowed_set or payload.get("status") != "current":
                continue
            key = (str(payload["doc_id"]), int(payload["chunk_index"]))
            payload["vector_score"] = float(pt.score)
            candidates_by_key[key] = payload

        for sec in self._bm25_candidates(query, allowed_set, limit=10):
            key = (str(sec["doc_id"]), int(sec["chunk_index"]))
            if key not in candidates_by_key:
                candidates_by_key[key] = sec

        candidates = list(candidates_by_key.values())
        if not candidates:
            return []

        rerank_scores = self.embedder.rerank(
            query,
            [c["embedding_text"] for c in candidates],
        )

        chunks: list[RetrievedChunk] = []
        for cand, r_score in zip(candidates, rerank_scores):
            chunks.append(
                RetrievedChunk(
                    doc_id=str(cand["doc_id"]),
                    title=str(cand["title"]),
                    team=str(cand["team"]),
                    date=str(cand["date"]),
                    version=str(cand["version"]),
                    chapter=str(cand.get("chapter", "")),
                    subsection=str(cand.get("subsection", "")),
                    section=str(cand["section"]),
                    section_id=str(cand["section_id"]),
                    text=str(cand["text"]),
                    vector_score=float(cand.get("vector_score", 0.0)),
                    rerank_score=float(r_score),
                )
            )

        chunks.sort(key=lambda c: c.rerank_score, reverse=True)
        return chunks[:k]

    def get_document_section(
        self,
        doc_id: str,
        section: str,
        user_team: str,
    ) -> dict[str, Any]:
        """Return a specific document section only if it exists and is accessible to user_team."""
        started = time.perf_counter()
        allowed = set(allowed_teams_for(user_team))
        norm_doc_id = (doc_id or "").strip().lower()
        norm_section_raw = (section or "").strip().lower()
        norm_section_slug = slugify(section or "")

        matched_doc: dict[str, Any] | None = None
        matched_sec: dict[str, Any] | None = None

        for doc in self.catalog.get("documents", []):
            if doc["doc_id"].lower() == norm_doc_id and doc.get("status") == "current":
                matched_doc = doc
                break

        if matched_doc is not None and matched_doc["team"] in allowed:
            for sec in matched_doc.get("sections", []):
                aliases = set(sec.get("aliases", []))
                if norm_section_raw in aliases or (norm_section_slug and norm_section_slug in aliases):
                    matched_sec = sec
                    break

        if matched_doc is None or matched_doc["team"] not in allowed or matched_sec is None:
            # Pad response time slightly so missing vs. restricted IDs exhibit uniform timing (Attack A2).
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            remaining_s = max(0.0, (self.settings.min_not_found_delay_ms - elapsed_ms) / 1000.0)
            if remaining_s > 0:
                time.sleep(remaining_s)
            return {
                "found": False,
                "message": GENERIC_NOT_FOUND,
            }

        return {
            "found": True,
            "doc_id": matched_sec["doc_id"],
            "title": matched_sec["title"],
            "team": matched_sec["team"],
            "date": matched_sec["date"],
            "version": matched_sec["version"],
            "section": matched_sec["section"],
            "section_id": matched_sec["section_id"],
            "text": matched_sec["text"],
        }

    def list_sources(self, user_team: str) -> list[dict[str, Any]]:
        """List accessible current documents without leaking restricted document metadata."""
        allowed = set(allowed_teams_for(user_team))
        sources: list[dict[str, Any]] = []
        for doc in self.catalog.get("documents", []):
            if doc.get("status") != "current" or doc["team"] not in allowed:
                continue
            sources.append(
                {
                    "doc_id": doc["doc_id"],
                    "title": doc["title"],
                    "team": doc["team"],
                    "date": doc["date"],
                    "version": doc["version"],
                    "sections": [sec["section"] for sec in doc.get("sections", [])],
                }
            )
        return sources
