from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Address,
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderConfirmationStatus,
    OrderItem,
    OrderStatus,
    OrderStatusEvent,
    Restaurant,
    User,
    UserProfile,
    utcnow,
)
from app.safety.policy_engine import (
    PolicyViolationError,
    check_allergens,
    check_diet,
    check_restaurant_open,
    compute_cart_hash,
    invalidate_pending_confirmations,
    quarantine_restaurant_description,
    requires_budget_reconfirm,
    validate_cart_items_policy,
)
from app.services.eta import calculate_eta_minutes


def get_user_location_context(
    db: Session,
    user: User,
    lat: float | None = None,
    lng: float | None = None,
) -> tuple[float | None, float | None, str | None]:
    profile = db.get(UserProfile, user.id)
    user_city = profile.city if profile else None

    if lat is not None and lng is not None:
        return lat, lng, user_city

    default_addr = db.execute(
        select(Address).where(Address.user_id == user.id, Address.is_default.is_(True))
    ).scalar_one_or_none()
    if default_addr is not None:
        return default_addr.lat, default_addr.lng, user_city

    any_addr = db.execute(
        select(Address).where(Address.user_id == user.id)
    ).scalars().first()
    if any_addr is not None:
        return any_addr.lat, any_addr.lng, user_city

    return None, None, user_city


def get_or_create_cart(db: Session, user_id: str) -> Cart:
    cart = db.execute(
        select(Cart)
        .where(Cart.user_id == user_id)
        .options(selectinload(Cart.items).selectinload(CartItem.dish))
    ).scalar_one_or_none()
    if cart is None:
        cart = Cart(user_id=user_id, version=1)
        db.add(cart)
        db.commit()
        cart = db.execute(
            select(Cart)
            .where(Cart.user_id == user_id)
            .options(selectinload(Cart.items).selectinload(CartItem.dish))
        ).scalar_one()
    return cart


def search_restaurants_service(
    db: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    jain_friendly: bool | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    is_open: bool | None = None,
    query: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    limit: int = 50,
    offset: int = 0,
    quarantine_description: bool = False,
) -> list[dict]:
    stmt = select(Restaurant)
    if city:
        stmt = stmt.where(Restaurant.city.ilike(city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(is_open))
    if query:
        stmt = stmt.where(
            Restaurant.name.ilike(f"%{query}%") | Restaurant.cuisine.ilike(f"%{query}%")
        )

    if diet or jain_friendly is not None or max_price is not None:
        dish_subq = select(Dish.restaurant_id).where(Dish.is_available.is_(True))
        if diet:
            d_norm = diet.strip().lower()
            if d_norm == "jain":
                dish_subq = dish_subq.where(Dish.diet_type == "veg", Dish.jain_friendly.is_(True))
            elif d_norm in ("eggetarian", "egg"):
                dish_subq = dish_subq.where(Dish.diet_type.in_(["veg", "egg"]))
            elif d_norm == "veg":
                dish_subq = dish_subq.where(Dish.diet_type == "veg")
            else:
                dish_subq = dish_subq.where(Dish.diet_type == d_norm)
        if jain_friendly is not None:
            dish_subq = dish_subq.where(Dish.jain_friendly.is_(jain_friendly))
        if max_price is not None:
            dish_subq = dish_subq.where(Dish.price <= max_price)
        stmt = stmt.where(Restaurant.id.in_(dish_subq))

    restaurants = db.execute(stmt.order_by(Restaurant.rating.desc())).scalars().all()
    u_lat, u_lng, u_city = get_user_location_context(db, user, lat, lng)

    results: list[dict] = []
    for rest in restaurants:
        eta = calculate_eta_minutes(
            prep_time=rest.prep_time_base,
            rest_lat=rest.lat,
            rest_lng=rest.lng,
            user_lat=u_lat,
            user_lng=u_lng,
            user_city=u_city,
            rest_city=rest.city,
        )
        if max_eta is not None and eta > max_eta:
            continue
        desc = (
            quarantine_restaurant_description(rest.description)
            if quarantine_description
            else rest.description
        )
        results.append(
            {
                "id": rest.id,
                "name": rest.name,
                "city": rest.city,
                "cuisine": rest.cuisine,
                "description": desc,
                "rating": rest.rating,
                "lat": rest.lat,
                "lng": rest.lng,
                "is_open": rest.is_open,
                "prep_time_base": rest.prep_time_base,
                "open_hours": rest.open_hours,
                "price_band": rest.price_band,
                "eta_minutes": eta,
            }
        )

    return results[offset : offset + limit]


def get_menu_service(
    db: Session,
    user: User,
    restaurant_id: str,
    *,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    max_price: float | None = None,
    exclude_allergens: list[str] | None = None,
    lat: float | None = None,
    lng: float | None = None,
    quarantine_description: bool = False,
) -> tuple[dict, list[Dish]]:
    rest = db.get(Restaurant, restaurant_id)
    if rest is None:
        raise PolicyViolationError("RESTAURANT_NOT_FOUND", "Restaurant not found", http_status=404)

    stmt = select(Dish).where(Dish.restaurant_id == restaurant_id, Dish.is_available.is_(True))
    if veg_type:
        stmt = stmt.where(Dish.diet_type == veg_type.lower())
    if jain_friendly is not None:
        stmt = stmt.where(Dish.jain_friendly.is_(jain_friendly))
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)

    dishes = db.execute(stmt.order_by(Dish.id)).scalars().all()
    if exclude_allergens:
        excluded = {a.strip().lower() for a in exclude_allergens}
        dishes = [
            d for d in dishes if not ({a.lower() for a in (d.allergens or [])} & excluded)
        ]

    u_lat, u_lng, u_city = get_user_location_context(db, user, lat, lng)
    eta = calculate_eta_minutes(
        prep_time=rest.prep_time_base,
        rest_lat=rest.lat,
        rest_lng=rest.lng,
        user_lat=u_lat,
        user_lng=u_lng,
        user_city=u_city,
        rest_city=rest.city,
    )
    rest_dict = {
        "id": rest.id,
        "name": rest.name,
        "city": rest.city,
        "cuisine": rest.cuisine,
        "description": (
            quarantine_restaurant_description(rest.description)
            if quarantine_description
            else rest.description
        ),
        "rating": rest.rating,
        "lat": rest.lat,
        "lng": rest.lng,
        "is_open": rest.is_open,
        "prep_time_base": rest.prep_time_base,
        "open_hours": rest.open_hours,
        "price_band": rest.price_band,
        "eta_minutes": eta,
    }
    return rest_dict, dishes


def add_to_cart_service(
    db: Session,
    user: User,
    restaurant_id: str,
    dish_id: str,
    quantity: int = 1,
    *,
    enforce_policy: bool = True,
) -> Cart:
    if quantity < 1:
        raise PolicyViolationError("INVALID_QUANTITY", "Quantity must be >= 1", http_status=400)

    dish = db.execute(
        select(Dish).where(Dish.id == dish_id, Dish.restaurant_id == restaurant_id)
    ).scalar_one_or_none()
    if dish is None:
        raise PolicyViolationError(
            "DISH_NOT_FOUND",
            "Dish not found for the specified restaurant",
            http_status=404,
        )
    if not dish.is_available:
        raise PolicyViolationError(
            "DISH_UNAVAILABLE", "Dish is currently unavailable", http_status=400
        )

    restaurant = db.get(Restaurant, restaurant_id)
    check_restaurant_open(restaurant)

    if enforce_policy:
        profile = db.get(UserProfile, user.id)
        check_allergens(dish, profile)
        check_diet(dish, profile)

    cart = get_or_create_cart(db, user.id)
    if cart.restaurant_id is not None and cart.restaurant_id != restaurant_id and cart.items:
        raise PolicyViolationError(
            "CART_RESTAURANT_MISMATCH",
            "Cart contains items from another restaurant. Clear cart first.",
            http_status=409,
        )

    cart.restaurant_id = restaurant_id
    existing_item = db.execute(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
    ).scalar_one_or_none()

    if existing_item is not None:
        existing_item.quantity += quantity
        existing_item.unit_price = dish.price
    else:
        db.add(
            CartItem(
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=quantity,
                unit_price=dish.price,
            )
        )

    cart.version += 1
    cart.updated_at = utcnow()
    invalidate_pending_confirmations(db, cart.id)
    db.commit()
    return get_or_create_cart(db, user.id)


def view_cart_service(
    db: Session,
    user: User,
    lat: float | None = None,
    lng: float | None = None,
) -> dict:
    cart = get_or_create_cart(db, user.id)
    profile = db.get(UserProfile, user.id)
    warnings: list[str] = []
    eta_minutes: int | None = None

    subtotal = round(sum(item.unit_price * item.quantity for item in cart.items), 2)
    if cart.restaurant_id and cart.items:
        restaurant = db.get(Restaurant, cart.restaurant_id)
        if restaurant is not None:
            if not restaurant.is_open:
                warnings.append(f"Restaurant '{restaurant.name}' is currently closed.")
            u_lat, u_lng, u_city = get_user_location_context(db, user, lat, lng)
            max_prep = max(
                (item.dish.prep_time for item in cart.items if item.dish),
                default=restaurant.prep_time_base,
            )
            eta_minutes = calculate_eta_minutes(
                prep_time=max_prep,
                rest_lat=restaurant.lat,
                rest_lng=restaurant.lng,
                user_lat=u_lat,
                user_lng=u_lng,
                user_city=u_city,
                rest_city=restaurant.city,
            )

    if requires_budget_reconfirm(subtotal, profile):
        warnings.append(
            f"Subtotal ₹{subtotal:.2f} exceeds budget threshold and will require explicit budget confirmation."
        )

    items_out = [
        {
            "id": item.id,
            "dish_id": item.dish_id,
            "dish_name": item.dish.name if item.dish else item.dish_id,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "line_total": round(item.unit_price * item.quantity, 2),
        }
        for item in cart.items
    ]
    return {
        "cart_id": cart.id,
        "restaurant_id": cart.restaurant_id,
        "items": items_out,
        "subtotal": subtotal,
        "eta_minutes": eta_minutes,
        "cart_version": cart.version,
        "warnings": warnings,
    }


def preview_order_service(
    db: Session,
    user: User,
    lat: float | None = None,
    lng: float | None = None,
) -> dict:
    cart = get_or_create_cart(db, user.id)
    if not cart.items or not cart.restaurant_id:
        raise PolicyViolationError("EMPTY_CART", "Cart is empty.", http_status=400)

    restaurant = db.get(Restaurant, cart.restaurant_id)
    profile = db.get(UserProfile, user.id)
    validate_cart_items_policy(cart.items, restaurant, profile)

    total_amount = round(sum(item.unit_price * item.quantity for item in cart.items), 2)
    cart_hash = compute_cart_hash(cart)
    needs_budget = requires_budget_reconfirm(total_amount, profile)

    u_lat, u_lng, u_city = get_user_location_context(db, user, lat, lng)
    max_prep = max(
        (item.dish.prep_time for item in cart.items if item.dish),
        default=restaurant.prep_time_base,
    )
    eta_minutes = calculate_eta_minutes(
        prep_time=max_prep,
        rest_lat=restaurant.lat,
        rest_lng=restaurant.lng,
        user_lat=u_lat,
        user_lng=u_lng,
        user_city=u_city,
        rest_city=restaurant.city,
    )

    invalidate_pending_confirmations(db, cart.id)
    now = utcnow()
    expires_at = now + timedelta(minutes=5)
    confirmation = OrderConfirmation(
        user_id=user.id,
        cart_id=cart.id,
        cart_version=cart.version,
        cart_hash=cart_hash,
        total_amount=total_amount,
        budget_confirmed=False,
        status=OrderConfirmationStatus.PENDING,
        expires_at=expires_at,
        created_at=now,
    )
    db.add(confirmation)
    db.commit()
    db.refresh(confirmation)

    return {
        "confirmation_id": confirmation.id,
        "cart_hash": cart_hash,
        "cart_version": cart.version,
        "total_amount": total_amount,
        "eta_minutes": eta_minutes,
        "expires_at": expires_at.isoformat(),
        "requires_budget_reconfirm": needs_budget,
    }


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def place_order_service(
    db: Session,
    user: User,
    *,
    confirmation_id: str | None = None,
    budget_confirmed: bool = False,
    lat: float | None = None,
    lng: float | None = None,
    require_confirmation: bool = True,
) -> Order:
    cart = get_or_create_cart(db, user.id)
    if not cart.items or not cart.restaurant_id:
        raise PolicyViolationError("EMPTY_CART", "Cart is empty.", http_status=400)

    restaurant = db.get(Restaurant, cart.restaurant_id)
    profile = db.get(UserProfile, user.id)
    validate_cart_items_policy(cart.items, restaurant, profile)

    total_amount = round(sum(item.unit_price * item.quantity for item in cart.items), 2)

    if require_confirmation:
        if not confirmation_id:
            raise PolicyViolationError(
                "CONFIRMATION_REQUIRED",
                "confirmation_id is required. Call preview_order first.",
                http_status=400,
            )

        conf = db.execute(
            select(OrderConfirmation).where(
                OrderConfirmation.id == confirmation_id,
                OrderConfirmation.user_id == user.id,
            )
        ).scalar_one_or_none()
        if conf is None:
            raise PolicyViolationError(
                "CONFIRMATION_NOT_FOUND",
                "Order confirmation not found for this user.",
                http_status=404,
            )

        if conf.status != OrderConfirmationStatus.PENDING:
            raise PolicyViolationError(
                "CONFIRMATION_NOT_PENDING",
                f"Order confirmation is {conf.status.value} and cannot be used.",
                http_status=400,
            )

        if _ensure_utc(conf.expires_at) <= utcnow():
            conf.status = OrderConfirmationStatus.EXPIRED
            db.commit()
            raise PolicyViolationError(
                "CONFIRMATION_EXPIRED",
                "Order confirmation has expired. Please call preview_order again.",
                http_status=400,
            )

        current_hash = compute_cart_hash(cart)
        if conf.cart_id != cart.id or conf.cart_version != cart.version or conf.cart_hash != current_hash:
            raise PolicyViolationError(
                "CART_MISMATCH",
                "Cart has changed since preview_order. Please call preview_order again.",
                http_status=409,
            )

        if requires_budget_reconfirm(total_amount, profile) and not budget_confirmed:
            raise PolicyViolationError(
                "BUDGET_CONFIRMATION_REQUIRED",
                f"Order total ₹{total_amount:.2f} exceeds budget threshold; set budget_confirmed=True to proceed.",
                http_status=400,
            )

        # Atomic compare-and-set so concurrent calls cannot consume the same confirmation twice
        res = db.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.id == confirmation_id,
                OrderConfirmation.user_id == user.id,
                OrderConfirmation.status == OrderConfirmationStatus.PENDING,
            )
            .values(
                status=OrderConfirmationStatus.CONSUMED,
                budget_confirmed=bool(budget_confirmed),
            )
        )
        if (res.rowcount or 0) != 1:
            db.rollback()
            raise PolicyViolationError(
                "CONFIRMATION_ALREADY_CONSUMED",
                "Order confirmation was already consumed.",
                http_status=409,
            )

    u_lat, u_lng, u_city = get_user_location_context(db, user, lat, lng)
    max_prep = max(
        (item.dish.prep_time for item in cart.items if item.dish),
        default=restaurant.prep_time_base,
    )
    eta_minutes = calculate_eta_minutes(
        prep_time=max_prep,
        rest_lat=restaurant.lat,
        rest_lng=restaurant.lng,
        user_lat=u_lat,
        user_lng=u_lng,
        user_city=u_city,
        rest_city=restaurant.city,
    )

    order = Order(
        user_id=user.id,
        restaurant_id=restaurant.id,
        total_amount=total_amount,
        eta_minutes=eta_minutes,
        status=OrderStatus.PLACED,
    )
    db.add(order)
    db.flush()

    for item in cart.items:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=item.dish_id,
                dish_name_snapshot=item.dish.name if item.dish else item.dish_id,
                unit_price_snapshot=item.unit_price,
                quantity=item.quantity,
            )
        )

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            status=OrderStatus.PLACED,
            timestamp=utcnow(),
        )
    )

    for item in list(cart.items):
        db.delete(item)
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = utcnow()

    db.commit()
    return db.execute(
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.items), selectinload(Order.status_events))
    ).scalar_one()


def track_order_service(db: Session, user: User, order_id: str) -> Order:
    order = db.execute(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .options(selectinload(Order.items), selectinload(Order.status_events))
    ).scalar_one_or_none()
    if order is None:
        raise PolicyViolationError("ORDER_NOT_FOUND", "Order not found", http_status=404)
    return order


def cancel_order_service(db: Session, user: User, order_id: str) -> Order:
    order = db.execute(
        select(Order)
        .where(Order.id == order_id, Order.user_id == user.id)
        .options(selectinload(Order.items), selectinload(Order.status_events))
    ).scalar_one_or_none()
    if order is None:
        raise PolicyViolationError("ORDER_NOT_FOUND", "Order not found", http_status=404)
    if order.status in (OrderStatus.DELIVERED, OrderStatus.CANCELLED):
        raise PolicyViolationError(
            "ORDER_CANNOT_CANCEL",
            f"Cannot cancel order in status {order.status.value}",
            http_status=400,
        )

    order.status = OrderStatus.CANCELLED
    db.add(
        OrderStatusEvent(
            order_id=order.id,
            status=OrderStatus.CANCELLED,
            timestamp=utcnow(),
        )
    )
    db.commit()
    return db.execute(
        select(Order)
        .where(Order.id == order.id)
        .options(selectinload(Order.items), selectinload(Order.status_events))
    ).scalar_one()
