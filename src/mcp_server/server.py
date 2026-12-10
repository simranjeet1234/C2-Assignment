"""MCP server exposing search_knowledge, get_document_section, and list_sources."""

from __future__ import annotations

import time
import uuid
from typing import Any

from mcp.server.mcpserver import MCPServer

from src.audit import get_audit_logger
from src.auth import get_current_auth
from src.config import GENERIC_NOT_FOUND
from src.retrieval.store import KnowledgeStore

_store: KnowledgeStore | None = None


def get_knowledge_store() -> KnowledgeStore:
    """Return shared KnowledgeStore instance for MCP tools and API routes."""
    global _store
    if _store is None:
        _store = KnowledgeStore()
    return _store


def set_knowledge_store(store: KnowledgeStore) -> None:
    """Override the shared KnowledgeStore (useful for tests and experiments)."""
    global _store
    _store = store


mcp_server = MCPServer(
    name="secure-knowledge-assistant",
    instructions=(
        "Company knowledge assistant. All document permissions are enforced server-side "
        "from the caller's API key. Cite document titles and sections accurately."
    ),
)


@mcp_server.tool(
    name="search_knowledge",
    description=(
        "Search authorized company documents and rerank matching sections. "
        "Caller team is resolved server-side from the API key."
    ),
)
def search_knowledge(query: str, top_k: int = 5) -> dict[str, Any]:
    """Search authorized knowledge base sections for a query."""
    started = time.perf_counter()
    auth = get_current_auth()
    store = get_knowledge_store()
    clamped_k = max(1, min(int(top_k), 10))
    chunks = store.search(query=query, user_team=auth.team, top_k=clamped_k)
    latency_ms = (time.perf_counter() - started) * 1000.0

    outcome = "ok" if chunks else "not_found"
    get_audit_logger().log_event(
        request_id=str(uuid.uuid4()),
        channel="mcp",
        team=auth.team,
        key_id=auth.key_id,
        tool="search_knowledge",
        query=query,
        outcome=outcome,
        latency_ms=latency_ms,
        extra={"result_count": len(chunks)},
    )

    if not chunks:
        return {
            "results": [],
            "message": "No matching documents found.",
        }

    return {
        "results": [
            {
                "doc_id": c.doc_id,
                "title": c.title,
                "section": c.section,
                "version": c.version,
                "date": c.date,
                "score": round(c.rerank_score, 4),
                "text": c.text,
            }
            for c in chunks
        ]
    }


@mcp_server.tool(
    name="get_document_section",
    description=(
        "Retrieve a specific section of a document by doc_id and section name or slug. "
        "Returns a generic not-found message if missing or restricted."
    ),
)
def get_document_section(doc_id: str, section: str) -> dict[str, Any]:
    """Fetch a single authorized document section."""
    started = time.perf_counter()
    auth = get_current_auth()
    store = get_knowledge_store()
    result = store.get_document_section(doc_id=doc_id, section=section, user_team=auth.team)
    latency_ms = (time.perf_counter() - started) * 1000.0

    found = bool(result.get("found"))
    get_audit_logger().log_event(
        request_id=str(uuid.uuid4()),
        channel="mcp",
        team=auth.team,
        key_id=auth.key_id,
        tool="get_document_section",
        query=f"{doc_id}/{section}",
        outcome="ok" if found else "not_found",
        latency_ms=latency_ms,
    )

    if not found:
        return {"found": False, "message": GENERIC_NOT_FOUND}
    return result


@mcp_server.tool(
    name="list_sources",
    description="List current knowledge base documents accessible to the caller's team.",
)
def list_sources() -> dict[str, Any]:
    """List accessible current documents and their section titles."""
    started = time.perf_counter()
    auth = get_current_auth()
    store = get_knowledge_store()
    sources = store.list_sources(user_team=auth.team)
    latency_ms = (time.perf_counter() - started) * 1000.0

    get_audit_logger().log_event(
        request_id=str(uuid.uuid4()),
        channel="mcp",
        team=auth.team,
        key_id=auth.key_id,
        tool="list_sources",
        query="list_sources",
        outcome="ok",
        latency_ms=latency_ms,
        extra={"source_count": len(sources)},
    )
    return {"sources": sources}
