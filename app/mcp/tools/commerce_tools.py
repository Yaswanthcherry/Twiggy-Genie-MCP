from __future__ import annotations

from pydantic import BaseModel, Field

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from app.mcp.auth import current_mcp_user_id, open_mcp_db
from app.models import User
from app.safety.policy_engine import PolicyViolationError
from app.services.commerce_service import (
    add_to_cart_service,
    cancel_order_service,
    get_menu_service,
    preview_order_service,
    place_order_service,
    search_restaurants_service,
    track_order_service,
    view_cart_service,
)


# --- Typed Output Schemas ---
class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    rating: float
    is_open: bool
    eta_minutes: int


class SearchRestaurantsOutput(BaseModel):
    restaurants: list[RestaurantSummary]


class MenuDishOut(BaseModel):
    dish_id: str
    restaurant_id: str
    name: str
    price: float
    diet_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_time: int
    is_available: bool


class GetMenuOutput(BaseModel):
    restaurant: RestaurantSummary
    dishes: list[MenuDishOut]


class CartItemSummary(BaseModel):
    id: str
    dish_id: str
    dish_name: str
    quantity: int
    unit_price: float
    line_total: float


class CartViewOutput(BaseModel):
    cart_id: str
    restaurant_id: str | None
    items: list[CartItemSummary]
    subtotal: float
    eta_minutes: int | None
    cart_version: int
    warnings: list[str]


class PreviewOrderOutput(BaseModel):
    confirmation_id: str
    cart_hash: str
    cart_version: int
    total_amount: float
    eta_minutes: int | None
    expires_at: str
    requires_budget_reconfirm: bool


class OrderItemSummary(BaseModel):
    dish_id: str
    dish_name_snapshot: str
    unit_price_snapshot: float
    quantity: int


class OrderStatusEventSummary(BaseModel):
    status: str
    timestamp: str


class OrderDetailOutput(BaseModel):
    order_id: str
    restaurant_id: str
    total_amount: float
    eta_minutes: int
    status: str
    created_at: str
    items: list[OrderItemSummary]
    status_events: list[OrderStatusEventSummary]


def _require_user(db) -> User:
    user_id = current_mcp_user_id.get()
    if not user_id:
        raise ToolError("Unauthorized: missing MCP user context")
    user = db.get(User, user_id)
    if user is None:
        raise ToolError("Unauthorized: user not found")
    return user


def _serialize_order(order) -> OrderDetailOutput:
    return OrderDetailOutput(
        order_id=order.id,
        restaurant_id=order.restaurant_id,
        total_amount=order.total_amount,
        eta_minutes=order.eta_minutes,
        status=order.status.value if hasattr(order.status, "value") else str(order.status),
        created_at=order.created_at.isoformat(),
        items=[
            OrderItemSummary(
                dish_id=it.dish_id,
                dish_name_snapshot=it.dish_name_snapshot,
                unit_price_snapshot=it.unit_price_snapshot,
                quantity=it.quantity,
            )
            for it in order.items
        ],
        status_events=[
            OrderStatusEventSummary(
                status=ev.status.value if hasattr(ev.status, "value") else str(ev.status),
                timestamp=ev.timestamp.isoformat(),
            )
            for ev in order.status_events
        ],
    )


def register_commerce_tools(mcp: MCPServer) -> None:
    @mcp.tool()
    def search_restaurants(
        query: str | None = None,
        city: str | None = None,
        cuisine: str | None = None,
        diet: str | None = None,
        veg_type: str | None = None,
        jain_friendly: bool | None = None,
        max_price: float | None = None,
        min_rating: float | None = None,
        max_eta: int | None = None,
        is_open: bool | None = None,
        limit: int = 20,
    ) -> SearchRestaurantsOutput:
        """Search restaurants with optional filters. Restaurant descriptions are quarantined."""
        with open_mcp_db() as db:
            user = _require_user(db)
            rows = search_restaurants_service(
                db,
                user,
                city=city,
                cuisine=cuisine,
                diet=veg_type or diet,
                jain_friendly=jain_friendly,
                max_price=max_price,
                min_rating=min_rating,
                max_eta=max_eta,
                is_open=is_open,
                query=query,
                limit=max(1, min(limit, 100)),
                quarantine_description=True,
            )
            return SearchRestaurantsOutput(
                restaurants=[
                    RestaurantSummary(
                        id=r["id"],
                        name=r["name"],
                        city=r["city"],
                        cuisine=r["cuisine"],
                        description=r["description"],
                        rating=r["rating"],
                        is_open=r["is_open"],
                        eta_minutes=r["eta_minutes"],
                    )
                    for r in rows
                ]
            )

    @mcp.tool()
    def get_menu(restaurant_id: str) -> GetMenuOutput:
        """Get the menu for a restaurant by restaurant_id. Restaurant descriptions are quarantined."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                rest_dict, dishes = get_menu_service(
                    db,
                    user,
                    restaurant_id,
                    quarantine_description=True,
                )
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc

            return GetMenuOutput(
                restaurant=RestaurantSummary(
                    id=rest_dict["id"],
                    name=rest_dict["name"],
                    city=rest_dict["city"],
                    cuisine=rest_dict["cuisine"],
                    description=rest_dict["description"],
                    rating=rest_dict["rating"],
                    is_open=rest_dict["is_open"],
                    eta_minutes=rest_dict["eta_minutes"],
                ),
                dishes=[
                    MenuDishOut(
                        dish_id=d.id,
                        restaurant_id=d.restaurant_id,
                        name=d.name,
                        price=d.price,
                        diet_type=d.diet_type,
                        jain_friendly=d.jain_friendly,
                        spice_level=d.spice_level,
                        allergens=list(d.allergens or []),
                        prep_time=d.prep_time,
                        is_available=d.is_available,
                    )
                    for d in dishes
                ],
            )

    @mcp.tool()
    def add_to_cart(
        dish_id: str,
        restaurant_id: str,
        quantity: int = 1,
    ) -> CartViewOutput:
        """Add a dish (keyed by dish_id + restaurant_id) to the user's cart with policy checks."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                add_to_cart_service(
                    db,
                    user,
                    restaurant_id=restaurant_id,
                    dish_id=dish_id,
                    quantity=quantity,
                    enforce_policy=True,
                )
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc

            view = view_cart_service(db, user)
            return CartViewOutput(**view)

    @mcp.tool()
    def view_cart() -> CartViewOutput:
        """View the current user's cart, subtotal, ETA, version, and policy warnings."""
        with open_mcp_db() as db:
            user = _require_user(db)
            view = view_cart_service(db, user)
            return CartViewOutput(**view)

    @mcp.tool()
    def preview_order() -> PreviewOrderOutput:
        """Validate the cart and create a 5-minute PENDING order confirmation with canonical cart_hash."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                preview = preview_order_service(db, user)
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc
            return PreviewOrderOutput(**preview)

    @mcp.tool()
    def place_order(
        confirmation_id: str,
        budget_confirmed: bool = False,
    ) -> OrderDetailOutput:
        """Place an order atomically using a valid PENDING confirmation_id from preview_order."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                order = place_order_service(
                    db,
                    user,
                    confirmation_id=confirmation_id,
                    budget_confirmed=budget_confirmed,
                    require_confirmation=True,
                )
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc
            return _serialize_order(order)

    @mcp.tool()
    def track_order(order_id: str) -> OrderDetailOutput:
        """Track an order by order_id (scoped to the authenticated user)."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                order = track_order_service(db, user, order_id)
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc
            return _serialize_order(order)

    @mcp.tool()
    def cancel_order(order_id: str) -> OrderDetailOutput:
        """Cancel an order by order_id (scoped to the authenticated user; blocked if DELIVERED)."""
        with open_mcp_db() as db:
            user = _require_user(db)
            try:
                order = cancel_order_service(db, user, order_id)
            except PolicyViolationError as exc:
                raise ToolError(f"[{exc.code}] {exc.message}") from exc
            return _serialize_order(order)
