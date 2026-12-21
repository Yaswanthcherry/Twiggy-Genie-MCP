from __future__ import annotations

import json
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Iterator

import jwt
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.database import get_db
from app.models import User

current_mcp_user_id: ContextVar[str | None] = ContextVar("current_mcp_user_id", default=None)

_db_provider_override: Callable[[], Iterator[Session]] | None = None


def set_mcp_db_provider(provider: Callable[[], Iterator[Session]] | None) -> None:
    global _db_provider_override
    _db_provider_override = provider


@contextmanager
def open_mcp_db() -> Iterator[Session]:
    provider = _db_provider_override or get_db
    gen = provider()
    db = next(gen)
    try:
        yield db
    finally:
        try:
            next(gen)
        except StopIteration:
            pass


def _decode_bearer_token(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def authenticate_mcp_token(token: str) -> str:
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.PyJWTError as exc:
        raise ValueError("Invalid or expired authentication token") from exc

    user_id = payload.get("sub")
    if not user_id:
        raise ValueError("Invalid authentication token")

    with open_mcp_db() as db:
        user = db.get(User, user_id)
        if user is None:
            raise ValueError("User not found")
    return user_id


class MCPAuthMiddleware:
    """ASGI middleware enforcing per-user Bearer JWT authentication on /mcp."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        token = _decode_bearer_token(headers.get("authorization"))
        if not token:
            await self._send_401(send, "Missing Bearer authentication token")
            return

        try:
            user_id = authenticate_mcp_token(token)
        except ValueError as exc:
            await self._send_401(send, str(exc))
            return

        ctx_token = current_mcp_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            current_mcp_user_id.reset(ctx_token)

    @staticmethod
    async def _send_401(send: Send, detail: str) -> None:
        body = json.dumps({"detail": detail}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("latin1")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
