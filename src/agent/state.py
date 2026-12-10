"""LangGraph state definition for the Secure Knowledge Assistant."""

from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    """Typed state passed between LangGraph nodes."""

    question: str
    user_team: str
    search_query: str
    rewrite_count: int
    rewrote_query: bool
    route: str
    retrieved_docs: list[dict[str, Any]]
    relevant_docs: list[dict[str, Any]]
    answer: str
    citations: list[dict[str, Any]]
    refused: bool
