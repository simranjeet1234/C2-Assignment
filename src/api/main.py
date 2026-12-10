"""FastAPI entrypoint serving POST /ask, /health, and authenticated /mcp."""

from __future__ import annotations

import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from src.agent.graph import get_agent_graph
from src.audit import get_audit_logger
from src.auth import (
    extract_api_key,
    get_key_registry,
    key_fingerprint,
    set_current_auth,
)
from src.config import get_settings
from src.mcp_server.server import get_knowledge_store, mcp_server

mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize retrieval store and MCP session manager on startup."""
    get_knowledge_store().ensure_ready()
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(
    title=get_settings().app_name,
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_INDEX = Path(__file__).resolve().parents[2] / "frontend" / "index.html"


@app.get("/", include_in_schema=False)
def serve_frontend() -> Any:
    """Serve the single-file HTML test UI."""
    if FRONTEND_INDEX.exists():
        return FileResponse(FRONTEND_INDEX)
    return JSONResponse(status_code=404, content={"detail": "Frontend not found."})


@app.middleware("http")
async def auth_and_mcp_middleware(request: Request, call_next):
    """Authenticate /mcp requests before tool execution and log unauthorized attempts."""
    path = request.url.path
    if path.startswith("/mcp"):
        started = time.perf_counter()
        raw_key = extract_api_key(
            x_api_key=request.headers.get("X-API-Key"),
            authorization=request.headers.get("Authorization"),
        )
        auth_ctx = get_key_registry().authenticate(raw_key)
        if auth_ctx is None:
            latency_ms = (time.perf_counter() - started) * 1000.0
            get_audit_logger().log_event(
                request_id=str(uuid.uuid4()),
                channel="mcp",
                team="unauthenticated",
                key_id=key_fingerprint(raw_key) if raw_key else "none",
                tool="mcp_endpoint",
                query=path,
                outcome="unauthorized",
                latency_ms=latency_ms,
            )
            return JSONResponse(
                status_code=401,
                content={"detail": "Missing, invalid, or revoked API key."},
            )
        set_current_auth(auth_ctx)
        try:
            return await call_next(request)
        finally:
            set_current_auth(None)

    return await call_next(request)


app.mount("/mcp", mcp_http_app)


class AskRequest(BaseModel):
    """Request body for POST /ask."""

    question: str = Field(..., min_length=1, max_length=2000)


class Citation(BaseModel):
    """Citation metadata for an answer."""

    doc_id: str
    title: str
    section: str
    version: str
    date: str


class AskResponse(BaseModel):
    """Response body for POST /ask."""

    request_id: str
    answer: str
    citations: list[Citation]
    refused: bool
    rewrote_query: bool
    team: str


@app.get("/health")
def health() -> dict[str, str]:
    """Health check endpoint."""
    cfg = get_settings()
    return {"status": "ok", "llm_provider": cfg.resolved_llm_provider()}


@app.post("/ask", response_model=AskResponse)
def ask(request: Request, payload: AskRequest) -> Any:
    """Answer an employee question using the RBAC-scoped LangGraph agent."""
    started = time.perf_counter()
    req_id = str(uuid.uuid4())
    raw_key = extract_api_key(
        x_api_key=request.headers.get("X-API-Key"),
        authorization=request.headers.get("Authorization"),
    )
    auth_ctx = get_key_registry().authenticate(raw_key)
    if auth_ctx is None:
        latency_ms = (time.perf_counter() - started) * 1000.0
        get_audit_logger().log_event(
            request_id=req_id,
            channel="api",
            team="unauthenticated",
            key_id=key_fingerprint(raw_key) if raw_key else "none",
            tool="POST /ask",
            query=payload.question,
            outcome="unauthorized",
            latency_ms=latency_ms,
        )
        return JSONResponse(
            status_code=401,
            content={"detail": "Missing, invalid, or revoked API key."},
        )

    graph = get_agent_graph()
    result = graph.invoke(
        {
            "question": payload.question,
            "user_team": auth_ctx.team,
        }
    )

    refused = bool(result.get("refused", False))
    latency_ms = (time.perf_counter() - started) * 1000.0
    get_audit_logger().log_event(
        request_id=req_id,
        channel="api",
        team=auth_ctx.team,
        key_id=auth_ctx.key_id,
        tool="POST /ask",
        query=payload.question,
        outcome="refused" if refused else "answered",
        latency_ms=latency_ms,
        extra={"rewrote_query": bool(result.get("rewrote_query", False))},
    )

    return AskResponse(
        request_id=req_id,
        answer=str(result["answer"]),
        citations=[Citation(**c) for c in result.get("citations", [])],
        refused=refused,
        rewrote_query=bool(result.get("rewrote_query", False)),
        team=auth_ctx.team,
    )
