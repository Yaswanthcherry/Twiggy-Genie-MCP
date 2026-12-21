from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models import Order, OrderStatus, OrderStatusEvent, utcnow

logger = logging.getLogger(__name__)

ORDER_TRANSITIONS: dict[OrderStatus, OrderStatus] = {
    OrderStatus.PLACED: OrderStatus.ACCEPTED,
    OrderStatus.ACCEPTED: OrderStatus.PREPARING,
    OrderStatus.PREPARING: OrderStatus.OUT_FOR_DELIVERY,
    OrderStatus.OUT_FOR_DELIVERY: OrderStatus.DELIVERED,
}


def advance_orders_once(db: Session) -> int:
    """
    Advance all active (non-terminal) orders by one lifecycle step and record
    an OrderStatusEvent for each transition. Returns number of orders advanced.
    """
    active_statuses = list(ORDER_TRANSITIONS.keys())
    orders = db.execute(
        select(Order).where(Order.status.in_(active_statuses))
    ).scalars().all()

    advanced = 0
    for order in orders:
        next_status = ORDER_TRANSITIONS.get(order.status)
        if next_status is None:
            continue
        order.status = next_status
        db.add(
            OrderStatusEvent(
                order_id=order.id,
                status=next_status,
                timestamp=utcnow(),
            )
        )
        advanced += 1

    if advanced > 0:
        db.commit()
    return advanced


async def order_status_simulator_loop(stop_event: asyncio.Event) -> None:
    """Background loop periodically advancing active orders through their lifecycle."""
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=settings.ORDER_STATUS_INTERVAL_SECONDS
            )
        except asyncio.TimeoutError:
            pass

        if stop_event.is_set():
            break

        try:
            with SessionLocal() as db:
                advance_orders_once(db)
        except Exception:
            logger.exception("Error in order status simulator tick")
