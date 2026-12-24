from __future__ import annotations

import enum
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field


class AgentState(str, enum.Enum):
    IDLE = "IDLE"
    INTENT_ANALYSIS = "INTENT_ANALYSIS"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    DISCOVERY = "DISCOVERY"
    CART_EDITING = "CART_EDITING"
    PREVIEW_READY = "PREVIEW_READY"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    ORDER_PLACEMENT = "ORDER_PLACEMENT"
    ORDER_TRACKING = "ORDER_TRACKING"
    COMPLETED = "COMPLETED"


class ChatMessage(BaseModel):
    role: str  # user | assistant
    content: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ConversationSession(BaseModel):
    session_id: str
    user_id: str
    state: AgentState = AgentState.IDLE
    messages: list[ChatMessage] = Field(default_factory=list)
    active_cart_snapshot: dict[str, Any] | None = None
    last_restaurant_id: str | None = None
    last_dish_id: str | None = None
    last_dish_name: str | None = None
    last_order_id: str | None = None
    pending_confirmation_id: str | None = None
    requires_budget_reconfirm: bool = False
    pending_suggestions: list[dict[str, Any]] = Field(default_factory=list)
    recent_placed_order: dict[str, Any] | None = None
    recent_cancelled_order: dict[str, Any] | None = None
    pending_cart_clear_and_add: dict[str, Any] | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class SessionStore:
    """Thread-safe in-memory session store strictly scoped by (user_id, session_id)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, ConversationSession] = {}

    def get_or_create(self, user_id: str, session_id: str | None = None) -> ConversationSession:
        with self._lock:
            sid = session_id or str(uuid.uuid4())
            existing = self._sessions.get(sid)
            if existing is not None:
                if existing.user_id != user_id:
                    raise PermissionError("Session belongs to another user")
                return existing
            session = ConversationSession(session_id=sid, user_id=user_id)
            self._sessions[sid] = session
            return session

    def get_for_user(self, user_id: str, session_id: str) -> ConversationSession | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None or session.user_id != user_id:
                return None
            return session

    def save(self, session: ConversationSession) -> None:
        with self._lock:
            session.updated_at = datetime.now(timezone.utc)
            self._sessions[session.session_id] = session


session_store = SessionStore()
