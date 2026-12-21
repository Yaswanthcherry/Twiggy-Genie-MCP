from __future__ import annotations

from contextlib import asynccontextmanager

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from app.mcp.auth import MCPAuthMiddleware
from app.mcp.tools.commerce_tools import register_commerce_tools

mcp_server = MCPServer("twiggy-commerce")
register_commerce_tools(mcp_server)


class _MCPAppDispatcher:
    """Delegates to the current Streamable HTTP Starlette app built per lifespan."""

    def __init__(self) -> None:
        self.app = self._build_raw_app()

    def _build_raw_app(self):
        # Reset cached session manager so multiple app lifespans (e.g. pytest TestClient) work cleanly
        if hasattr(mcp_server, "_session_manager"):
            mcp_server._session_manager = None
        return mcp_server.streamable_http_app(
            streamable_http_path="/",
            json_response=True,
            stateless_http=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
        )

    def rebuild(self) -> None:
        self.app = self._build_raw_app()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self.app(scope, receive, send)


_dispatcher = _MCPAppDispatcher()
mcp_asgi_app = MCPAuthMiddleware(_dispatcher)


@asynccontextmanager
async def mcp_lifespan():
    _dispatcher.rebuild()
    async with mcp_server.session_manager.run():
        yield
