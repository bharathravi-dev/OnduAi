"""A small MCP server with fictional news. Copy this folder to start a data source of your own.

It has no access to the OnduAI database or keys. OnduAI sends it search words and dates only.
"""

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

PORT = int(os.environ.get("PORT", "9000"))
EVENTS: list[dict[str, Any]] = json.loads((Path(__file__).parent / "events.json").read_text(encoding="utf-8"))["items"]

server = MCPServer("sample-events")


@server.tool()
def search_news(query: str, since: date, until: date, limit: int = 10) -> dict[str, Any]:
    """News that shares a word with the query, published between two days."""
    words = {w for w in query.lower().split() if len(w) > 2}
    found = [
        e
        for e in EVENTS
        if since <= date.fromisoformat(e["publishedAt"]) <= until
        and words & set(f"{e['title']} {e['text']}".lower().split())
    ]
    return {"items": found[:limit]}


@server.tool()
def fetch_webpage(url: str) -> dict[str, Any]:
    """One page of this source."""
    return {"items": [e for e in EVENTS if e["url"] == url]}


if __name__ == "__main__":
    # Only requests addressed to this service by name are answered.
    names = [f"{host}:{PORT}" for host in ("sample-events", "localhost", "127.0.0.1")]
    server.run(
        "streamable-http",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=PORT,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=names),
    )
