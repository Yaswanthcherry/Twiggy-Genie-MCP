from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.language_normalizer import NormalizedInput
from app.agent.rewriter import RewrittenPrompt
from app.agent.state import AgentState, ConversationSession
from app.models import Dish, Order, Restaurant, UserProfile
from app.safety.policy_engine import PolicyViolationError, check_allergens, check_diet


class RouteDecision(BaseModel):
    action: Literal["CLARIFY_RETURNING", "CLARIFY_COLD_START", "ACT"]
    clarifying_question: str | None = None
    suggestions: list[dict[str, Any]] = Field(default_factory=list)


_GENERIC_STOPWORDS = {
    "i",
    "need",
    "want",
    "order",
    "get",
    "me",
    "some",
    "something",
    "food",
    "dinner",
    "lunch",
    "breakfast",
    "please",
    "a",
    "an",
    "the",
    "to",
    "eat",
    "craving",
    "have",
    "for",
    "konchem",
    "cheyi",
    "kavali",
    "chahiye",
    "ek",
    "plate",
    "hai",
    "karo",
    "do",
    "please",
    "naku",
    "edayina",
    "tinalani",
    "undi",
    "chey",
    "cheyi",
    "ga",
    "peena",
    "pina",
    "kuch",
    "bhi",
    "hai",
    "aur",
    "light",
    "under",
    "below",
    "less",
    "than",
    "max",
    "within",
    "plates",
    "plate",
    "of",
    "moderately",
    "spicy",
    "a",
    "little",
}


def _extract_food_keywords(text: str) -> list[str]:
    cleaned = re.sub(r"\b\d+(?:\.\d+)?\b", "", text.lower())
    words = re.findall(r"[a-zA-Z]+", cleaned)
    return [w for w in words if w not in _GENERIC_STOPWORDS and len(w) >= 3]


def _is_vague_request(normalized: NormalizedInput, session: ConversationSession) -> bool:
    if session.state == AgentState.AWAITING_CONFIRMATION and (
        normalized.is_affirmative or normalized.is_negative
    ):
        return False
    if normalized.intent_action in (
        "edit_quantity",
        "swap",
        "clear_cart",
        "cancel",
        "track",
        "view_cart",
        "confirm",
    ):
        return False
    # Specific restaurant or dish ID mentioned -> clear request
    if re.search(r"\bR\d{3}\b|\bD\d{4}\b", normalized.original_text, re.IGNORECASE):
        return False
    if session.state == AgentState.NEEDS_CLARIFICATION:
        return False

    lower = normalized.original_text.lower()
    # Explicit quantity/plate or explicit beverage request -> act directly
    if normalized.quantity_hint is not None:
        return False
    if any(b in lower for b in ("juice", "lassi", "chai", "coffee", "shake", "soda", "cola", "tea", "drink")):
        return False

    keywords = _extract_food_keywords(normalized.normalized_text)
    if not keywords:
        return True
    # Broad non-order query with a single ingredient (e.g. "I need paneer") -> clarify
    if normalized.intent_action == "search" and len(keywords) == 1 and re.search(r"\b(need|want|craving)\b", lower):
        return True
    return False


def _find_matching_popular_dishes(
    db: Session,
    rewritten: RewrittenPrompt,
    keywords: list[str],
    min_spice: int | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    profile = db.get(UserProfile, rewritten.user_id)
    stmt = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.is_open.is_(True), Dish.is_available.is_(True))
    )
    if rewritten.hard_constraints.city:
        stmt = stmt.where(Restaurant.city.ilike(rewritten.hard_constraints.city))
    if rewritten.hard_constraints.default_budget is not None:
        stmt = stmt.where(Dish.price <= rewritten.hard_constraints.default_budget)
    if min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= min_spice)

    rows = db.execute(stmt.order_by(Dish.popularity_score.desc())).all()

    matched: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    for dish, rest in rows:
        try:
            check_allergens(dish, profile)
            check_diet(dish, profile)
        except PolicyViolationError:
            continue

        item = {
            "dish_id": dish.id,
            "restaurant_id": rest.id,
            "restaurant_name": rest.name,
            "dish_name": dish.name,
            "price": dish.price,
            "spice_level": dish.spice_level,
            "rating": dish.popularity_score,
        }
        name_lower = dish.name.lower()
        if keywords and any(k in name_lower for k in keywords):
            matched.append(item)
            if len(matched) >= limit:
                break
        elif len(fallback) < limit:
            fallback.append(item)

    return matched if matched else fallback


def route_intent(
    db: Session,
    normalized: NormalizedInput,
    rewritten: RewrittenPrompt,
    session: ConversationSession,
    past_orders: list[Order],
) -> RouteDecision:
    if not _is_vague_request(normalized, session):
        return RouteDecision(action="ACT")

    keywords = _extract_food_keywords(normalized.normalized_text)
    profile = db.get(UserProfile, rewritten.user_id)

    # Returning user with order history -> suggest their past favorite matching dish
    if past_orders:
        for order in past_orders:
            rest = db.get(Restaurant, order.restaurant_id)
            if rest is None or not rest.is_open:
                continue
            for item in getattr(order, "items", []) or []:
                dish = db.execute(
                    select(Dish).where(Dish.id == item.dish_id, Dish.restaurant_id == rest.id)
                ).scalar_one_or_none()
                if dish is None or not dish.is_available:
                    continue
                try:
                    check_allergens(dish, profile)
                    check_diet(dish, profile)
                except PolicyViolationError:
                    continue

                if not keywords or any(k in dish.name.lower() for k in keywords):
                    suggestion = {
                        "dish_id": dish.id,
                        "restaurant_id": rest.id,
                        "restaurant_name": rest.name,
                        "dish_name": dish.name,
                        "price": dish.price,
                        "spice_level": dish.spice_level,
                    }
                    return RouteDecision(
                        action="CLARIFY_RETURNING",
                        clarifying_question=(
                            f"Welcome back! Would you like to order your past favorite "
                            f"{dish.name} (₹{dish.price:.0f}) from {rest.name}?"
                        ),
                        suggestions=[suggestion],
                    )

    min_spice: int | None = None
    if normalized.spice_hint in ("medium", "high"):
        min_spice = 3

    # Cold-start user (or no matching past order) -> rank 2-3 popular safe dishes
    suggestions = _find_matching_popular_dishes(db, rewritten, keywords, min_spice=min_spice, limit=3)
    if not suggestions:
        return RouteDecision(
            action="ACT",
        )

    opts = ", ".join(
        f"{i + 1}) {s['dish_name']} from {s['restaurant_name']} (₹{s['price']:.0f})"
        for i, s in enumerate(suggestions)
    )
    return RouteDecision(
        action="CLARIFY_COLD_START",
        clarifying_question=f"I found {len(suggestions)} options matching your preferences: {opts}. Which one would you like?",
        suggestions=suggestions,
    )
