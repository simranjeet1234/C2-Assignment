"""Optional stdio entrypoint for local MCP clients (e.g. Claude Desktop)."""

from __future__ import annotations

import os
import sys

from src.auth import get_key_registry, set_current_auth
from src.mcp_server.server import get_knowledge_store, mcp_server


def main() -> None:
    """Authenticate MCP_API_KEY once on startup and serve MCP over stdio."""
    raw_key = os.getenv("MCP_API_KEY", "").strip()
    auth = get_key_registry().authenticate(raw_key)
    if auth is None:
        print("Unauthorized: set a valid MCP_API_KEY environment variable.", file=sys.stderr)
        sys.exit(1)

    get_knowledge_store().ensure_ready()
    set_current_auth(auth)
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()
