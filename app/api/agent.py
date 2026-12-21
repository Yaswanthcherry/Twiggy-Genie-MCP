from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agent.orchestrator import run_genie_turn
from app.agent.state import ConversationSession, session_store
from app.auth import get_current_user, security
from app.database import get_db
from app.models import Order, OrderStatus, OrderStatusEvent, User

router = APIRouter(prefix="/api", tags=["agent"])


class AgentChatRequest(BaseModel):
    message: str
    session_id: str | None = None
    use_rewriter_and_router: bool = True


@router.post("/agent/chat")
async def agent_chat_stream(
    req: AgentChatRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
        )
    bearer_token = credentials.credentials

    try:
        # Ensure session ownership check happens before streaming starts
        session_store.get_or_create(current_user.id, req.session_id)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found") from exc

    async def event_generator():
        async for ev in run_genie_turn(
            db=db,
            user=current_user,
            bearer_token=bearer_token,
            user_message=req.message,
            session_id=req.session_id,
            use_asgi_transport=True,
            use_rewriter_and_router=req.use_rewriter_and_router,
        ):
            yield f"event: {ev.event}\ndata: {json.dumps(ev.data)}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@router.get("/agent/sessions/{session_id}", response_model=ConversationSession)
def get_agent_session(
    session_id: str,
    current_user: User = Depends(get_current_user),
) -> ConversationSession:
    session = session_store.get_for_user(current_user.id, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return session


@router.get("/orders/{order_id}/stream")
async def stream_order_status(
    order_id: str,
    once: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    order = db.execute(
        select(Order)
        .where(Order.id == order_id, Order.user_id == current_user.id)
        .options(selectinload(Order.status_events))
    ).scalar_one_or_none()
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found")

    async def order_event_generator():
        seen_event_ids: set[str] = set()
        while True:
            db.expire_all()
            current_order = db.execute(
                select(Order)
                .where(Order.id == order_id, Order.user_id == current_user.id)
                .options(selectinload(Order.status_events))
            ).scalar_one_or_none()
            if current_order is None:
                break

            for ev in current_order.status_events:
                if ev.id not in seen_event_ids:
                    seen_event_ids.add(ev.id)
                    payload = {
                        "order_id": current_order.id,
                        "status": ev.status.value,
                        "eta_minutes": current_order.eta_minutes,
                        "timestamp": ev.timestamp.isoformat(),
                    }
                    yield f"event: order_status\ndata: {json.dumps(payload)}\n\n"

            if once or current_order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
                break
            await asyncio.sleep(1.0)

    return StreamingResponse(order_event_generator(), media_type="text/event-stream")
