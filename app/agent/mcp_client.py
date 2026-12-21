from __future__ import annotations

from typing import Any

import httpx

from app.config import settings
from app.mcp.server import mcp_asgi_app


class MCPToolError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class MCPHttpClient:
    """
    HTTP client for our own /mcp Streamable HTTP endpoint using the user's Bearer JWT token.
    Uses in-process ASGI transport by default when talking to localhost inside the same FastAPI app,
    or real HTTP when MCP_SERVER_URL points externally.
    """

    def __init__(self, bearer_token: str, use_asgi_transport: bool = True) -> None:
        self.bearer_token = bearer_token
        self.use_asgi_transport = use_asgi_transport

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.bearer_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        }

        if self.use_asgi_transport:
            transport = httpx.ASGITransport(app=mcp_asgi_app)
            async with httpx.AsyncClient(transport=transport, base_url="http://twiggy.local") as client:
                resp = await client.post("/", headers=self._headers(), json=payload)
        else:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(settings.MCP_SERVER_URL, headers=self._headers(), json=payload)

        if resp.status_code == 401:
            raise MCPToolError("Unauthorized (401) calling MCP server")
        resp.raise_for_status()

        body = resp.json()
        if "error" in body:
            raise MCPToolError(str(body["error"]))

        result = body.get("result", {})
        if result.get("isError"):
            texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
            raise MCPToolError("\n".join(texts) or f"Tool {name} failed")

        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        return result
