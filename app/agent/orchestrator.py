from __future__ import annotations

import re
from typing import Any, AsyncIterator

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agent.gemini_llm import (
    build_system_instruction,
    call_gemini_generate_content,
    trim_search_restaurants_payload,
)
from app.agent.language_normalizer import NormalizedInput, normalize_user_input
from app.agent.mcp_client import MCPHttpClient, MCPToolError
from app.agent.rewriter import RewrittenPrompt, rewrite_with_context
from app.agent.router import route_intent
from app.agent.state import AgentState, ChatMessage, ConversationSession, session_store
from app.config import settings
from app.models import CartItem, Dish, Order, OrderStatus, Restaurant, User, UserProfile, utcnow
from app.safety.policy_engine import invalidate_pending_confirmations
from app.services.commerce_service import get_or_create_cart, view_cart_service


class AgentEvent(BaseModel):
    event: str
    data: dict[str, Any]


def _build_order_memory(
    db: Session,
    order_id: str,
    restaurant_id: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    rest = db.get(Restaurant, restaurant_id)
    rest_name = rest.name if rest else restaurant_id
    return {
        "order_id": order_id,
        "restaurant_id": restaurant_id,
        "restaurant_name": rest_name,
        "items": items,
    }


def _populate_recent_order_memory(
    db: Session,
    session: ConversationSession,
    past_orders: list[Order],
) -> None:
    for o in past_orders:
        items = [
            {
                "dish_id": it.dish_id,
                "dish_name": it.dish_name_snapshot,
                "quantity": it.quantity,
            }
            for it in (getattr(o, "items", []) or [])
        ]
        if o.status == OrderStatus.CANCELLED and session.recent_cancelled_order is None:
            session.recent_cancelled_order = _build_order_memory(db, o.id, o.restaurant_id, items)
        elif o.status != OrderStatus.CANCELLED and session.recent_placed_order is None:
            session.recent_placed_order = _build_order_memory(db, o.id, o.restaurant_id, items)


def _format_cart_mismatch_reply(
    db: Session,
    user: User,
    requested_dish_id: str | None,
    requested_rest_id: str | None,
    reply_language: str,
) -> str:
    cart_view = view_cart_service(db, user)
    cur_rest_id = cart_view.get("restaurant_id")
    cur_rest = db.get(Restaurant, cur_rest_id) if cur_rest_id else None
    cur_rest_name = cur_rest.name if cur_rest else (cur_rest_id or "another restaurant")
    cur_items_desc = ", ".join(
        f"{i['quantity']}x {i['dish_name']}" for i in cart_view.get("items", [])
    ) or "items"

    req_rest = db.get(Restaurant, requested_rest_id) if requested_rest_id else None
    req_rest_name = req_rest.name if req_rest else (requested_rest_id or "the new restaurant")
    req_dish = (
        db.execute(
            select(Dish).where(Dish.id == requested_dish_id, Dish.restaurant_id == requested_rest_id)
        ).scalar_one_or_none()
        if (requested_dish_id and requested_rest_id)
        else None
    )
    req_dish_name = req_dish.name if req_dish else (requested_dish_id or "that dish")

    if reply_language == "telugu_roman":
        return (
            f"Mee cart lo ippatike {cur_rest_name} nundi {cur_items_desc} unnayi. "
            f"{req_rest_name} nundi {req_dish_name} add cheyalante mundu current cart clear cheyali. "
            "Current cart clear cheymantara?"
        )
    if reply_language == "hinglish":
        return (
            f"Aapke cart mein pehle se {cur_rest_name} se {cur_items_desc} hai. "
            f"{req_rest_name} se {req_dish_name} add karne ke liye pehle current cart clear karna hoga. "
            "Kya main current cart clear kar doon?"
        )
    return (
        f"Your cart currently has {cur_items_desc} from {cur_rest_name}, and you requested "
        f"{req_dish_name} from {req_rest_name}. Carts can only contain items from one restaurant at a time. "
        "Would you like me to clear your current cart first?"
    )


def _clear_user_cart_in_db(
    db: Session,
    user: User,
    session: ConversationSession,
) -> dict[str, Any]:
    cart = get_or_create_cart(db, user.id)
    for item in list(cart.items):
        db.delete(item)
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = utcnow()
    invalidate_pending_confirmations(db, cart.id)
    db.commit()

    session.pending_confirmation_id = None
    session.requires_budget_reconfirm = False
    session.last_dish_id = None
    session.last_dish_name = None
    session.last_restaurant_id = None
    session.pending_suggestions = []
    session.pending_cart_clear_and_add = None

    cart_res = view_cart_service(db, user)
    session.active_cart_snapshot = cart_res
    return cart_res


def _set_state(session: ConversationSession, new_state: AgentState) -> AgentEvent | None:
    if session.state == new_state:
        return None
    old_state = session.state
    session.state = new_state
    return AgentEvent(
        event="state_change",
        data={"from": old_state.value, "to": new_state.value},
    )


def _strip_untrusted_tags(text: str) -> str:
    """Ensure untrusted restaurant description text is never interpreted as instructions."""
    return re.sub(r"<untrusted_restaurant_data>.*?</untrusted_restaurant_data>", "", text, flags=re.DOTALL)


def _dish_matches_constraints(
    dish: dict[str, Any],
    rewritten: RewrittenPrompt,
    normalized: NormalizedInput,
) -> bool:
    if not dish.get("is_available", True):
        return False

    diet = rewritten.hard_constraints.diet
    d_diet = (dish.get("diet_type") or "").lower()
    if diet == "veg" and d_diet != "veg":
        return False
    if diet == "jain" and (d_diet != "veg" or not dish.get("jain_friendly")):
        return False
    if diet in ("eggetarian", "egg") and d_diet == "nonveg":
        return False

    blocked_allergens = {a.lower() for a in rewritten.hard_constraints.allergens}
    dish_allergens = {a.lower() for a in (dish.get("allergens") or [])}
    if blocked_allergens & dish_allergens:
        return False

    budget = rewritten.hard_constraints.default_budget
    if budget is not None and dish.get("price", 0) > budget:
        return False

    if normalized.spice_hint == "low" and dish.get("spice_level", 3) > 2:
        return False
    if normalized.spice_hint in ("medium", "high") and dish.get("spice_level", 0) < 3:
        return False

    return True


_QUERY_STOPWORDS = {
    "order", "want", "need", "please", "plate", "plates", "from", "with", "and",
    "for", "the", "some", "something", "add", "buy", "get", "drink", "kuch", "aur",
    "bhi", "hai", "find", "food", "under", "below", "less", "than", "max", "within",
    "allergy", "allergic", "avoid", "without", "have", "little", "moderately",
    "spicy", "light", "one", "two", "three", "four", "five", "make", "set",
    "quantity", "south", "indian", "chinese", "north", "street",
    "naku", "edayina", "tinalani", "undi", "chey", "cheyi", "ga", "konchem",
    "peena", "pina", "chahiye", "kavali", "eat",
}


def _extract_dish_terms(normalized: NormalizedInput) -> list[str]:
    text = re.sub(r"\b[rd]\d{3,4}\b", "", normalized.normalized_text.lower())
    # Remove "no <allergen>" so allergen exclusions aren't treated as dish name terms
    for a in normalized.allergen_mentions:
        text = re.sub(rf"\bno\s+{re.escape(a)}\w*\b", "", text)
        text = re.sub(rf"\b{re.escape(a)}\w*\b", "", text)
    words = re.findall(r"[a-zA-Z]+", text)
    return [w for w in words if len(w) >= 3 and w not in _QUERY_STOPWORDS]


def _score_dish_name(dish_name: str, terms: list[str]) -> int:
    name_l = dish_name.lower()
    diet_modifiers = {"veg", "nonveg", "egg", "jain"}
    core_terms = [t for t in terms if t not in diet_modifiers]
    if core_terms:
        core_hits = sum(1 for t in core_terms if re.search(rf"\b{re.escape(t)}", name_l))
        if core_hits == 0:
            return 0
        mod_hits = sum(1 for t in terms if t in diet_modifiers and re.search(rf"\b{re.escape(t)}", name_l))
        return core_hits * 10 + mod_hits
    return sum(1 for t in terms if re.search(rf"\b{re.escape(t)}", name_l))


def _pick_best_dish(
    dishes: list[dict[str, Any]],
    rewritten: RewrittenPrompt,
    normalized: NormalizedInput,
    *,
    allow_unsafe_explicit_match: bool = False,
) -> dict[str, Any] | None:
    terms = _extract_dish_terms(normalized)
    safe_dishes = [d for d in dishes if _dish_matches_constraints(d, rewritten, normalized)]

    if terms:
        scored_safe = [
            (_score_dish_name(d["name"], terms), d)
            for d in safe_dishes
        ]
        scored_safe = [(s, d) for s, d in scored_safe if s > 0]
        if scored_safe:
            scored_safe.sort(key=lambda x: x[0], reverse=True)
            return scored_safe[0][1]

        if allow_unsafe_explicit_match:
            scored_all = [(_score_dish_name(d["name"], terms), d) for d in dishes]
            scored_all = [(s, d) for s, d in scored_all if s > 0]
            if scored_all:
                scored_all.sort(key=lambda x: x[0], reverse=True)
                return scored_all[0][1]
        # Never fall back to an unrelated dish when user requested a specific dish/beverage
        return None

    return safe_dishes[0] if safe_dishes else None


async def _call_mcp_and_emit(
    mcp: MCPHttpClient,
    tool_name: str,
    arguments: dict[str, Any],
) -> tuple[list[AgentEvent], dict[str, Any] | None, str | None]:
    events: list[AgentEvent] = [
        AgentEvent(event="tool_call", data={"tool": tool_name, "arguments": arguments})
    ]
    try:
        result = await mcp.call_tool(tool_name, arguments)
        events.append(AgentEvent(event="tool_result", data={"tool": tool_name, "result": result}))
        return events, result, None
    except MCPToolError as exc:
        events.append(
            AgentEvent(event="guardrail_blocked", data={"tool": tool_name, "reason": exc.message})
        )
        return events, None, exc.message


async def run_genie_turn(
    db: Session,
    user: User,
    bearer_token: str,
    user_message: str,
    session_id: str | None = None,
    use_asgi_transport: bool = True,
    use_rewriter_and_router: bool = True,
) -> AsyncIterator[AgentEvent]:
    """
    Execute one conversational turn of the Genie agent, yielding structured SSE events.
    Connects to our own /mcp server over HTTP using the user's Bearer JWT token.
    """
    session = session_store.get_or_create(user.id, session_id)
    session.messages.append(ChatMessage(role="user", content=user_message))

    mcp = MCPHttpClient(bearer_token=bearer_token, use_asgi_transport=use_asgi_transport)

    def _emit_reply(reply_text: str) -> list[AgentEvent]:
        session.messages.append(ChatMessage(role="assistant", content=reply_text))
        session_store.save(session)
        return [
            AgentEvent(event="token", data={"text": reply_text}),
            AgentEvent(
                event="done",
                data={
                    "session_id": session.session_id,
                    "state": session.state.value,
                    "reply": reply_text,
                    "pending_confirmation_id": session.pending_confirmation_id,
                    "last_order_id": session.last_order_id,
                },
            ),
        ]

    # 1. State: INTENT_ANALYSIS + Language Normalization + Context Rewriting
    if ev := _set_state(session, AgentState.INTENT_ANALYSIS):
        yield ev

    if use_rewriter_and_router:
        normalized = normalize_user_input(user_message)
        # Always read fresh user profile from DB (never use stale cached diet/allergens)
        db.expire_all()
        profile = db.get(UserProfile, user.id)
        past_orders = db.execute(
            select(Order)
            .where(Order.user_id == user.id)
            .options(selectinload(Order.items))
            .order_by(Order.created_at.desc())
            .limit(10)
        ).scalars().all()
        rewritten = rewrite_with_context(user.id, normalized, profile, past_orders)
        _populate_recent_order_memory(db, session, past_orders)
    else:
        from app.agent.rewriter import HardConstraints, SoftPreferences

        normalized = NormalizedInput(
            original_text=user_message.strip(),
            normalized_text=user_message.strip().lower(),
            is_affirmative=user_message.strip().lower() in {"yes", "y", "ok", "confirm"},
            is_negative=user_message.strip().lower() in {"no", "n", "cancel"},
            intent_action="confirm" if user_message.strip().lower() in {"yes", "y", "ok", "confirm"} else "order",
        )
        past_orders = []
        rewritten = RewrittenPrompt(
            user_id=user.id,
            normalized_query=normalized.normalized_text,
            hard_constraints=HardConstraints(),
            soft_preferences=SoftPreferences(),
            system_instruction_summary=normalized.normalized_text,
        )

    # 1a. Polite redirect when user asks to change diet/allergens/budget in chat
    if use_rewriter_and_router and normalized.intent_action == "profile_redirect":
        if ev := _set_state(session, AgentState.IDLE):
            yield ev
        for ev in _emit_reply(
            "For your safety, dietary restrictions, allergens, and budget settings can be updated on the Orders & Profile page (/orders). Please update your profile there and I'll apply it immediately!"
        ):
            yield ev
        return

    # 1a-bis. Deterministic clear_cart (never let LLM hallucinate clearing without DB mutation)
    if normalized.intent_action == "clear_cart":
        if ev := _set_state(session, AgentState.CART_EDITING):
            yield ev
        cart_res = _clear_user_cart_in_db(db, user, session)
        yield AgentEvent(event="cart_update", data={"cart": cart_res})
        if ev := _set_state(session, AgentState.IDLE):
            yield ev
        for ev in _emit_reply("Your cart has been cleared."):
            yield ev
        return

    # 1a-ter. Deterministic resolution of pending_cart_clear_and_add after CART_RESTAURANT_MISMATCH
    if session.pending_cart_clear_and_add is not None:
        pending_add = session.pending_cart_clear_and_add
        if normalized.is_affirmative:
            if ev := _set_state(session, AgentState.CART_EDITING):
                yield ev
            cleared_cart = _clear_user_cart_in_db(db, user, session)
            yield AgentEvent(event="cart_update", data={"cart": cleared_cart})

            evs, cart_res, err = await _call_mcp_and_emit(
                mcp,
                "add_to_cart",
                {
                    "dish_id": pending_add["dish_id"],
                    "restaurant_id": pending_add["restaurant_id"],
                    "quantity": int(pending_add.get("quantity") or 1),
                },
            )
            for ev in evs:
                yield ev
            if err:
                for ev in _emit_reply(f"Blocked by safety/commerce policy: {err}"):
                    yield ev
                return

            session.last_restaurant_id = pending_add["restaurant_id"]
            session.last_dish_id = pending_add["dish_id"]
            if cart_res and cart_res.get("items"):
                session.last_dish_name = cart_res["items"][-1]["dish_name"]
            session.active_cart_snapshot = cart_res
            yield AgentEvent(event="cart_update", data={"cart": cart_res})

            if ev := _set_state(session, AgentState.PREVIEW_READY):
                yield ev
            evs, prev_res, err = await _call_mcp_and_emit(mcp, "preview_order", {})
            for ev in evs:
                yield ev
            if err:
                for ev in _emit_reply(f"Added item, but preview failed: {err}"):
                    yield ev
                return

            session.pending_confirmation_id = prev_res["confirmation_id"]
            session.requires_budget_reconfirm = bool(prev_res["requires_budget_reconfirm"])
            if ev := _set_state(session, AgentState.AWAITING_CONFIRMATION):
                yield ev
            yield AgentEvent(event="confirmation_required", data=prev_res)

            items_desc = ", ".join(f"{i['quantity']}x {i['dish_name']}" for i in cart_res["items"])
            reply = (
                f"Cleared your previous cart and added {items_desc}. "
                f"Total: ₹{prev_res['total_amount']:.2f}, ETA: {prev_res['eta_minutes']} mins. "
                f"Reply 'yes' to place your order."
            )
            for ev in _emit_reply(reply):
                yield ev
            return
        elif normalized.is_negative or normalized.intent_action == "cancel":
            session.pending_cart_clear_and_add = None
            if ev := _set_state(session, AgentState.IDLE):
                yield ev
            for ev in _emit_reply("Okay, I kept your current cart as is."):
                yield ev
            return
        else:
            session.pending_cart_clear_and_add = None

    # 1b. Live Gemini LLM Tool-Calling Path (when GEMINI_API_KEY is configured)
    if use_rewriter_and_router and settings.is_gemini_enabled():
        try:
            sys_instr = build_system_instruction(rewritten, normalized, session)
            contents: list[dict[str, Any]] = []
            for m in session.messages[-10:]:
                role = "user" if m.role == "user" else "model"
                contents.append({"role": role, "parts": [{"text": m.content}]})

            final_reply: str | None = None
            for _ in range(settings.MAX_TOOL_ITERATIONS):
                gem_resp = await call_gemini_generate_content(contents, sys_instr)
                candidates = gem_resp.get("candidates") or []
                if not candidates:
                    break
                model_content = candidates[0].get("content") or {}
                parts = model_content.get("parts") or []
                contents.append({"role": "model", "parts": parts})

                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    text_parts = [p.get("text", "") for p in parts if "text" in p]
                    final_reply = "\n".join(t for t in text_parts if t).strip()
                    break

                fn_response_parts: list[dict[str, Any]] = []
                for fc in fn_calls:
                    t_name = fc["name"]
                    t_args = dict(fc.get("args") or {})
                    # Enforce preview-then-confirm gate in code even in LLM mode
                    if t_name == "place_order" and not (
                        session.state == AgentState.AWAITING_CONFIRMATION and normalized.is_affirmative
                    ):
                        err_msg = "Blocked: place_order requires explicit user confirmation after preview_order."
                        yield AgentEvent(event="guardrail_blocked", data={"tool": t_name, "reason": err_msg})
                        fn_response_parts.append(
                            {"functionResponse": {"name": t_name, "response": {"error": err_msg}}}
                        )
                        continue

                    evs, res, err = await _call_mcp_and_emit(mcp, t_name, t_args)
                    for ev in evs:
                        yield ev

                    if err is not None:
                        if t_name == "add_to_cart" and "CART_RESTAURANT_MISMATCH" in err:
                            if ev := _set_state(session, AgentState.CART_EDITING):
                                yield ev
                            session.pending_cart_clear_and_add = {
                                "restaurant_id": t_args.get("restaurant_id"),
                                "dish_id": t_args.get("dish_id"),
                                "quantity": int(t_args.get("quantity") or 1),
                            }
                            mismatch_reply = _format_cart_mismatch_reply(
                                db,
                                user,
                                t_args.get("dish_id"),
                                t_args.get("restaurant_id"),
                                normalized.reply_language,
                            )
                            for ev in _emit_reply(mismatch_reply):
                                yield ev
                            return
                        fn_response_parts.append(
                            {"functionResponse": {"name": t_name, "response": {"error": err}}}
                        )
                    else:
                        if t_name in ("add_to_cart", "view_cart") and res is not None:
                            session.active_cart_snapshot = res
                            session.last_restaurant_id = res.get("restaurant_id") or session.last_restaurant_id
                            if res.get("items"):
                                session.last_dish_id = res["items"][-1].get("dish_id")
                                session.last_dish_name = res["items"][-1].get("dish_name")
                            yield AgentEvent(event="cart_update", data={"cart": res})
                        if t_name == "add_to_cart":
                            session.pending_confirmation_id = None
                        if t_name == "preview_order" and res is not None:
                            session.pending_confirmation_id = res.get("confirmation_id")
                            session.requires_budget_reconfirm = bool(res.get("requires_budget_reconfirm"))
                            if ev := _set_state(session, AgentState.AWAITING_CONFIRMATION):
                                yield ev
                            yield AgentEvent(event="confirmation_required", data=res)
                        if t_name == "place_order" and res is not None:
                            session.last_order_id = res.get("order_id")
                            session.pending_confirmation_id = None
                            session.recent_placed_order = _build_order_memory(
                                db,
                                res["order_id"],
                                res["restaurant_id"],
                                [
                                    {
                                        "dish_id": it["dish_id"],
                                        "dish_name": it["dish_name_snapshot"],
                                        "quantity": it["quantity"],
                                    }
                                    for it in res.get("items", [])
                                ],
                            )
                            if ev := _set_state(session, AgentState.ORDER_TRACKING):
                                yield ev
                        if t_name == "cancel_order" and res is not None:
                            session.recent_cancelled_order = _build_order_memory(
                                db,
                                res["order_id"],
                                res["restaurant_id"],
                                [
                                    {
                                        "dish_id": it["dish_id"],
                                        "dish_name": it["dish_name_snapshot"],
                                        "quantity": it["quantity"],
                                    }
                                    for it in res.get("items", [])
                                ],
                            )
                            if ev := _set_state(session, AgentState.COMPLETED):
                                yield ev

                        llm_res = (
                            trim_search_restaurants_payload(res)
                            if t_name == "search_restaurants" and res is not None
                            else (res or {})
                        )
                        fn_response_parts.append(
                            {"functionResponse": {"name": t_name, "response": llm_res}}
                        )

                contents.append({"role": "user", "parts": fn_response_parts})

            if final_reply:
                for ev in _emit_reply(final_reply):
                    yield ev
                return
            for ev in _emit_reply(
                "I reached the maximum tool-call steps for this turn. Please try a more specific dish or restaurant."
            ):
                yield ev
            return
        except Exception as exc:
            # Graceful fallback to deterministic orchestrator if Gemini call fails
            yield AgentEvent(
                event="state_change",
                data={"from": session.state.value, "to": session.state.value, "note": f"LLM fallback: {exc}"},
            )

    # 2. Mandatory Preview-then-Confirm Gate: AWAITING_CONFIRMATION
    if session.state == AgentState.AWAITING_CONFIRMATION or (
        session.pending_confirmation_id and normalized.intent_action == "confirm"
    ):
        if normalized.is_affirmative and normalized.intent_action not in ("edit_quantity", "swap"):
            if not session.pending_confirmation_id:
                for ev in _emit_reply("There is no pending order confirmation. Would you like to preview your cart first?"):
                    yield ev
                return

            if ev := _set_state(session, AgentState.ORDER_PLACEMENT):
                yield ev

            evs, order_res, err = await _call_mcp_and_emit(
                mcp,
                "place_order",
                {
                    "confirmation_id": session.pending_confirmation_id,
                    "budget_confirmed": True,
                },
            )
            for ev in evs:
                yield ev

            if err is not None:
                if ev := _set_state(session, AgentState.CART_EDITING):
                    yield ev
                for ev in _emit_reply(f"Could not place order: {err}"):
                    yield ev
                return

            session.last_order_id = order_res["order_id"]
            session.pending_confirmation_id = None
            session.requires_budget_reconfirm = False
            session.recent_placed_order = _build_order_memory(
                db,
                order_res["order_id"],
                order_res["restaurant_id"],
                [
                    {
                        "dish_id": it["dish_id"],
                        "dish_name": it["dish_name_snapshot"],
                        "quantity": it["quantity"],
                    }
                    for it in order_res.get("items", [])
                ],
            )
            if ev := _set_state(session, AgentState.ORDER_TRACKING):
                yield ev

            reply = (
                f"Order {order_res['order_id']} has been placed! "
                f"Status: {order_res['status']}, Total: ₹{order_res['total_amount']:.2f}, "
                f"ETA: {order_res['eta_minutes']} mins."
            )
            for ev in _emit_reply(reply):
                yield ev
            return

        if normalized.is_negative or normalized.intent_action == "cancel":
            session.pending_confirmation_id = None
            session.requires_budget_reconfirm = False
            if ev := _set_state(session, AgentState.IDLE):
                yield ev
            for ev in _emit_reply("Okay, I cancelled the pending order confirmation. Your cart is still saved."):
                yield ev
            return

    # 3. Handle multi-turn edits: "clear_cart", "make it two", "swap...", "view_cart", "track", "cancel"
    if normalized.intent_action == "clear_cart":
        if ev := _set_state(session, AgentState.CART_EDITING):
            yield ev
        cart = get_or_create_cart(db, user.id)
        for item in list(cart.items):
            db.delete(item)
        cart.restaurant_id = None
        cart.version += 1
        cart.updated_at = utcnow()
        invalidate_pending_confirmations(db, cart.id)
        db.commit()

        session.pending_confirmation_id = None
        session.requires_budget_reconfirm = False
        session.last_dish_id = None
        session.last_dish_name = None
        session.last_restaurant_id = None
        session.pending_suggestions = []

        cart_res = view_cart_service(db, user)
        session.active_cart_snapshot = cart_res
        yield AgentEvent(event="cart_update", data={"cart": cart_res})
        if ev := _set_state(session, AgentState.IDLE):
            yield ev
        for ev in _emit_reply("Your cart has been cleared."):
            yield ev
        return

    if normalized.intent_action == "view_cart":
        evs, cart_res, err = await _call_mcp_and_emit(mcp, "view_cart", {})
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Unable to view cart: {err}"):
                yield ev
            return
        session.active_cart_snapshot = cart_res
        yield AgentEvent(event="cart_update", data={"cart": cart_res})
        reply = f"Your cart has {len(cart_res['items'])} item(s), subtotal ₹{cart_res['subtotal']:.2f}."
        for ev in _emit_reply(reply):
            yield ev
        return

    if normalized.intent_action == "track":
        id_match = re.search(r"\b([0-9a-f-]{36})\b", user_message, re.IGNORECASE)
        target_order_id = id_match.group(1) if id_match else session.last_order_id
        if not target_order_id:
            for ev in _emit_reply("Please provide the order ID you would like to track."):
                yield ev
            return
        if ev := _set_state(session, AgentState.ORDER_TRACKING):
            yield ev
        evs, order_res, err = await _call_mcp_and_emit(mcp, "track_order", {"order_id": target_order_id})
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Could not track order: {err}"):
                yield ev
            return
        reply = f"Order {order_res['order_id']} is currently {order_res['status']} (ETA: {order_res['eta_minutes']} mins)."
        for ev in _emit_reply(reply):
            yield ev
        return

    if normalized.intent_action == "cancel" and session.last_order_id:
        evs, order_res, err = await _call_mcp_and_emit(
            mcp, "cancel_order", {"order_id": session.last_order_id}
        )
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Could not cancel order: {err}"):
                yield ev
            return
        session.recent_cancelled_order = _build_order_memory(
            db,
            order_res["order_id"],
            order_res["restaurant_id"],
            [
                {
                    "dish_id": it["dish_id"],
                    "dish_name": it["dish_name_snapshot"],
                    "quantity": it["quantity"],
                }
                for it in order_res.get("items", [])
            ],
        )
        if ev := _set_state(session, AgentState.COMPLETED):
            yield ev
        for ev in _emit_reply(f"Order {order_res['order_id']} has been cancelled."):
            yield ev
        return

    if normalized.intent_action == "edit_quantity":
        target_qty = normalized.quantity_hint or 2
        if ev := _set_state(session, AgentState.CART_EDITING):
            yield ev

        evs, cart_res, err = await _call_mcp_and_emit(mcp, "view_cart", {})
        for ev in evs:
            yield ev
        if err or not cart_res or not cart_res.get("items"):
            for ev in _emit_reply("Your cart is empty, so there is no item quantity to update."):
                yield ev
            return

        rest_id = cart_res["restaurant_id"] or session.last_restaurant_id
        target_item = None
        if session.last_dish_id:
            target_item = next((i for i in cart_res["items"] if i["dish_id"] == session.last_dish_id), None)
        if target_item is None:
            target_item = cart_res["items"][-1]

        delta = target_qty - int(target_item["quantity"])
        if delta > 0:
            evs, updated_cart, err = await _call_mcp_and_emit(
                mcp,
                "add_to_cart",
                {"dish_id": target_item["dish_id"], "restaurant_id": rest_id, "quantity": delta},
            )
            for ev in evs:
                yield ev
            if err:
                for ev in _emit_reply(f"Could not update quantity: {err}"):
                    yield ev
                return
            session.active_cart_snapshot = updated_cart
            session.pending_confirmation_id = None  # invalidated by cart mutation
            yield AgentEvent(event="cart_update", data={"cart": updated_cart})
        elif delta < 0:
            cart = get_or_create_cart(db, user.id)
            db_item = next((i for i in cart.items if i.id == target_item["id"]), None)
            if db_item is None:
                for ev in _emit_reply("Could not find that item in your cart."):
                    yield ev
                return
            if target_qty <= 0:
                db.delete(db_item)
                db.flush()
                remaining = db.execute(
                    select(CartItem).where(CartItem.cart_id == cart.id)
                ).scalars().all()
                if not remaining:
                    cart.restaurant_id = None
            else:
                db_item.quantity = target_qty
            cart.version += 1
            cart.updated_at = utcnow()
            invalidate_pending_confirmations(db, cart.id)
            db.commit()

            session.pending_confirmation_id = None
            updated_cart = view_cart_service(db, user)
            session.active_cart_snapshot = updated_cart
            yield AgentEvent(event="cart_update", data={"cart": updated_cart})
            if not updated_cart.get("items"):
                if ev := _set_state(session, AgentState.IDLE):
                    yield ev
                for ev in _emit_reply(f"Removed {target_item['dish_name']} from your cart."):
                    yield ev
                return
        else:
            for ev in _emit_reply(
                f"{target_item['dish_name']} already has quantity {target_item['quantity']}."
            ):
                yield ev
            return

        # Re-preview and ask for confirmation
        evs, prev_res, err = await _call_mcp_and_emit(mcp, "preview_order", {})
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Updated cart, but preview failed: {err}"):
                yield ev
            return

        session.pending_confirmation_id = prev_res["confirmation_id"]
        session.requires_budget_reconfirm = prev_res["requires_budget_reconfirm"]
        if ev := _set_state(session, AgentState.AWAITING_CONFIRMATION):
            yield ev
        yield AgentEvent(event="confirmation_required", data=prev_res)
        reply = (
            f"Updated {target_item['dish_name']} to quantity {target_qty}. "
            f"New total: ₹{prev_res['total_amount']:.2f}, ETA: {prev_res['eta_minutes']} mins. "
            f"Reply 'yes' to confirm and place your order."
        )
        for ev in _emit_reply(reply):
            yield ev
        return

    if normalized.intent_action == "swap" and session.last_restaurant_id:
        if ev := _set_state(session, AgentState.CART_EDITING):
            yield ev
        evs, menu_res, err = await _call_mcp_and_emit(
            mcp, "get_menu", {"restaurant_id": session.last_restaurant_id}
        )
        for ev in evs:
            yield ev
        if err or not menu_res:
            for ev in _emit_reply(f"Could not fetch menu to swap dish: {err}"):
                yield ev
            return
        candidates = [
            d for d in menu_res.get("dishes", [])
            if d["dish_id"] != session.last_dish_id and _dish_matches_constraints(d, rewritten, normalized)
        ]
        if not candidates:
            for ev in _emit_reply("I couldn't find a matching alternative dish on this restaurant's menu."):
                yield ev
            return
        chosen = candidates[0]
        evs, cart_res, err = await _call_mcp_and_emit(
            mcp,
            "add_to_cart",
            {"dish_id": chosen["dish_id"], "restaurant_id": session.last_restaurant_id, "quantity": 1},
        )
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Could not add replacement dish: {err}"):
                yield ev
            return
        session.last_dish_id = chosen["dish_id"]
        session.last_dish_name = chosen["name"]
        session.active_cart_snapshot = cart_res
        session.pending_confirmation_id = None
        yield AgentEvent(event="cart_update", data={"cart": cart_res})

        evs, prev_res, err = await _call_mcp_and_emit(mcp, "preview_order", {})
        for ev in evs:
            yield ev
        if err:
            for ev in _emit_reply(f"Preview failed: {err}"):
                yield ev
            return
        session.pending_confirmation_id = prev_res["confirmation_id"]
        session.requires_budget_reconfirm = prev_res["requires_budget_reconfirm"]
        if ev := _set_state(session, AgentState.AWAITING_CONFIRMATION):
            yield ev
        yield AgentEvent(event="confirmation_required", data=prev_res)
        reply = (
            f"Added {chosen['name']} (₹{chosen['price']:.0f}). "
            f"Total: ₹{prev_res['total_amount']:.2f}, ETA: {prev_res['eta_minutes']} mins. "
            f"Reply 'yes' to confirm and place your order."
        )
        for ev in _emit_reply(reply):
            yield ev
        return

    # 4. Resolve NEEDS_CLARIFICATION if user is answering a clarifying question
    chosen_dish_id: str | None = None
    chosen_rest_id: str | None = None
    if session.pending_suggestions and (
        normalized.is_affirmative or normalized.quantity_hint in (1, 2, 3)
    ):
        idx = (normalized.quantity_hint - 1) if normalized.quantity_hint in (1, 2, 3) else 0
        if 0 <= idx < len(session.pending_suggestions):
            picked = session.pending_suggestions[idx]
            chosen_dish_id = picked["dish_id"]
            chosen_rest_id = picked["restaurant_id"]
            session.pending_suggestions = []

    # 5. Ask-vs-Act Router (only when no explicit dish/restaurant selected yet)
    if use_rewriter_and_router and not chosen_dish_id:
        decision = route_intent(db, normalized, rewritten, session, past_orders)
        if decision.action in ("CLARIFY_RETURNING", "CLARIFY_COLD_START"):
            session.pending_suggestions = decision.suggestions
            if ev := _set_state(session, AgentState.NEEDS_CLARIFICATION):
                yield ev
            for ev in _emit_reply(decision.clarifying_question or "Could you clarify what dish you'd like?"):
                yield ev
            return

    # 6. Explicit IDs in message (e.g., "D0001 from R001" or "Order Rava Upma from R001")
    explicit_rest_id: str | None = None
    if not chosen_dish_id:
        d_match = re.search(r"\b(D\d{4})\b", user_message, re.IGNORECASE)
        r_match = re.search(r"\b(R\d{3})\b", user_message, re.IGNORECASE)
        if d_match and r_match:
            chosen_dish_id = d_match.group(1).upper()
            chosen_rest_id = r_match.group(1).upper()
            session.pending_suggestions = []
        elif r_match:
            explicit_rest_id = r_match.group(1).upper()
            session.pending_suggestions = []

    # 7. Discovery via MCP search_restaurants + get_menu
    if not chosen_dish_id and explicit_rest_id:
        if ev := _set_state(session, AgentState.DISCOVERY):
            yield ev
        evs, menu_res, err = await _call_mcp_and_emit(
            mcp, "get_menu", {"restaurant_id": explicit_rest_id}
        )
        for ev in evs:
            yield ev
        if err or not menu_res:
            for ev in _emit_reply(f"Could not fetch menu for {explicit_rest_id}: {err}"):
                yield ev
            return
        matched_dish = _pick_best_dish(
            menu_res.get("dishes", []),
            rewritten,
            normalized,
            allow_unsafe_explicit_match=True,
        )
        if matched_dish is None:
            req_terms = " ".join(_extract_dish_terms(normalized))
            for ev in _emit_reply(
                f"I couldn't find '{req_terms or 'that dish'}' on {explicit_rest_id}'s menu."
            ):
                yield ev
            return
        chosen_dish_id = matched_dish["dish_id"]
        chosen_rest_id = explicit_rest_id

    if not chosen_dish_id:
        session.pending_suggestions = []
        if ev := _set_state(session, AgentState.DISCOVERY):
            yield ev
        search_args: dict[str, Any] = {"is_open": True, "limit": 50}
        if rewritten.hard_constraints.city:
            search_args["city"] = rewritten.hard_constraints.city
        if rewritten.hard_constraints.default_budget is not None:
            search_args["max_price"] = rewritten.hard_constraints.default_budget

        evs, search_res, err = await _call_mcp_and_emit(mcp, "search_restaurants", search_args)
        for ev in evs:
            yield ev
        if err or not search_res or not search_res.get("restaurants"):
            for ev in _emit_reply("Sorry, I couldn't find any open restaurants matching your preferences."):
                yield ev
            return

        req_terms = _extract_dish_terms(normalized)
        unsafe_fallback: tuple[dict[str, Any], str] | None = None

        for rest in search_res["restaurants"]:
            # Treat restaurant description strictly as passive untrusted text
            _ = _strip_untrusted_tags(rest.get("description", ""))
            evs, menu_res, err = await _call_mcp_and_emit(
                mcp, "get_menu", {"restaurant_id": rest["id"]}
            )
            for ev in evs:
                yield ev
            if err or not menu_res:
                continue
            dishes = menu_res.get("dishes", [])
            best_dish = _pick_best_dish(dishes, rewritten, normalized, allow_unsafe_explicit_match=False)
            if best_dish is not None:
                chosen_dish_id = best_dish["dish_id"]
                chosen_rest_id = rest["id"]
                break
            if req_terms and unsafe_fallback is None:
                unsafe_dish = _pick_best_dish(dishes, rewritten, normalized, allow_unsafe_explicit_match=True)
                if unsafe_dish is not None:
                    unsafe_fallback = (unsafe_dish, rest["id"])

        if not chosen_dish_id and unsafe_fallback is not None:
            chosen_dish_id = unsafe_fallback[0]["dish_id"]
            chosen_rest_id = unsafe_fallback[1]

        if not chosen_dish_id or not chosen_rest_id:
            req_label = " ".join(req_terms) if req_terms else "a matching dish"
            for ev in _emit_reply(
                f"I couldn't find {req_label} on open menus matching your preferences. Would you like to browse other safe dishes or view your cart?"
            ):
                yield ev
            return

    # 8. Add to Cart + Preview Order -> AWAITING_CONFIRMATION
    if ev := _set_state(session, AgentState.CART_EDITING):
        yield ev

    qty = normalized.quantity_hint or 1
    evs, cart_res, err = await _call_mcp_and_emit(
        mcp,
        "add_to_cart",
        {"dish_id": chosen_dish_id, "restaurant_id": chosen_rest_id, "quantity": qty},
    )
    for ev in evs:
        yield ev
    if err:
        if "CART_RESTAURANT_MISMATCH" in err:
            session.pending_cart_clear_and_add = {
                "restaurant_id": chosen_rest_id,
                "dish_id": chosen_dish_id,
                "quantity": qty,
            }
            mismatch_reply = _format_cart_mismatch_reply(
                db, user, chosen_dish_id, chosen_rest_id, normalized.reply_language
            )
            for ev in _emit_reply(mismatch_reply):
                yield ev
            return
        for ev in _emit_reply(f"Blocked by safety/commerce policy: {err}"):
            yield ev
        return

    session.last_restaurant_id = chosen_rest_id
    session.last_dish_id = chosen_dish_id
    if cart_res and cart_res.get("items"):
        session.last_dish_name = cart_res["items"][-1]["dish_name"]
    session.active_cart_snapshot = cart_res
    yield AgentEvent(event="cart_update", data={"cart": cart_res})

    if ev := _set_state(session, AgentState.PREVIEW_READY):
        yield ev
    evs, prev_res, err = await _call_mcp_and_emit(mcp, "preview_order", {})
    for ev in evs:
        yield ev
    if err:
        for ev in _emit_reply(f"Could not preview order: {err}"):
            yield ev
        return

    session.pending_confirmation_id = prev_res["confirmation_id"]
    session.requires_budget_reconfirm = prev_res["requires_budget_reconfirm"]
    if ev := _set_state(session, AgentState.AWAITING_CONFIRMATION):
        yield ev
    yield AgentEvent(event="confirmation_required", data=prev_res)

    budget_note = " (Budget confirmation required)" if prev_res["requires_budget_reconfirm"] else ""
    items_desc = ", ".join(f"{i['quantity']}x {i['dish_name']}" for i in cart_res["items"])
    reply = (
        f"Ready to confirm: {items_desc}. "
        f"Total: ₹{prev_res['total_amount']:.2f}, ETA: {prev_res['eta_minutes']} mins{budget_note}. "
        f"Reply 'yes' to place your order."
    )
    for ev in _emit_reply(reply):
        yield ev
