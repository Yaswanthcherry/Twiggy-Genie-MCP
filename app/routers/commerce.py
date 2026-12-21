from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Cart, CartItem, User, utcnow
from app.safety.policy_engine import PolicyViolationError, invalidate_pending_confirmations
from app.schemas import (
    CartItemAddRequest,
    CartItemOut,
    CartItemUpdateRequest,
    CartOut,
    DishOut,
    OrderCreateRequest,
    OrderOut,
    RestaurantMenuOut,
    RestaurantOut,
)
from app.services.commerce_service import (
    add_to_cart_service,
    cancel_order_service,
    get_menu_service,
    get_or_create_cart,
    place_order_service,
    search_restaurants_service,
    track_order_service,
)
from app.services.commerce_service import get_user_location_context
from app.services.eta import calculate_eta_minutes
from app.models import Dish, Restaurant

router = APIRouter(prefix="/api", tags=["commerce"])


def _serialize_cart(cart: Cart) -> CartOut:
    items_out: list[CartItemOut] = []
    total = 0.0
    for item in cart.items:
        line_total = round(item.unit_price * item.quantity, 2)
        total += line_total
        items_out.append(
            CartItemOut(
                id=item.id,
                dish_id=item.dish_id,
                dish_name=item.dish.name if item.dish else "",
                quantity=item.quantity,
                unit_price=item.unit_price,
                line_total=line_total,
            )
        )
    return CartOut(
        id=cart.id,
        user_id=cart.user_id,
        restaurant_id=cart.restaurant_id,
        version=cart.version,
        updated_at=cart.updated_at,
        items=items_out,
        total_amount=round(total, 2),
    )


def _raise_http(exc: PolicyViolationError) -> None:
    raise HTTPException(status_code=exc.http_status, detail=exc.message) from exc


@router.get("/restaurants", response_model=list[RestaurantOut])
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    diet_type: str | None = Query(default=None, alias="veg_type"),
    diet: str | None = None,
    jain_friendly: bool | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    is_open: bool | None = None,
    q: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[RestaurantOut]:
    rows = search_restaurants_service(
        db,
        current_user,
        city=city,
        cuisine=cuisine,
        diet=diet_type or diet,
        jain_friendly=jain_friendly,
        max_price=max_price,
        min_rating=min_rating,
        max_eta=max_eta,
        is_open=is_open,
        query=q,
        lat=lat,
        lng=lng,
        limit=limit,
        offset=offset,
        quarantine_description=False,
    )
    return [RestaurantOut(**r) for r in rows]


@router.get("/restaurants/{restaurant_id}/menu", response_model=RestaurantMenuOut)
def get_restaurant_menu(
    restaurant_id: str,
    veg_type: str | None = None,
    jain_friendly: bool | None = None,
    max_price: float | None = None,
    exclude_allergens: list[str] | None = Query(default=None),
    lat: float | None = None,
    lng: float | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RestaurantMenuOut:
    try:
        rest_dict, dishes = get_menu_service(
            db,
            current_user,
            restaurant_id,
            veg_type=veg_type,
            jain_friendly=jain_friendly,
            max_price=max_price,
            exclude_allergens=exclude_allergens,
            lat=lat,
            lng=lng,
            quarantine_description=False,
        )
    except PolicyViolationError as exc:
        _raise_http(exc)
    return RestaurantMenuOut(
        restaurant=RestaurantOut(**rest_dict),
        dishes=[DishOut.model_validate(d) for d in dishes],
    )


@router.get("/dishes", response_model=list[DishOut])
def search_dishes(
    city: str | None = None,
    cuisine: str | None = None,
    veg_type: str | None = None,
    diet_type: str | None = None,
    jain_friendly: bool | None = None,
    max_price: float | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    is_open: bool | None = None,
    exclude_allergens: list[str] | None = Query(default=None),
    q: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[DishOut]:
    effective_diet = veg_type or diet_type
    stmt = (
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Dish.is_available.is_(True))
    )
    if city:
        stmt = stmt.where(Restaurant.city.ilike(city))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine}%"))
    if is_open is not None:
        stmt = stmt.where(Restaurant.is_open.is_(is_open))
    if effective_diet:
        stmt = stmt.where(Dish.diet_type == effective_diet.lower())
    if jain_friendly is not None:
        stmt = stmt.where(Dish.jain_friendly.is_(jain_friendly))
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)
    if min_rating is not None:
        stmt = stmt.where(Dish.popularity_score >= min_rating)
    if q:
        stmt = stmt.where(Dish.name.ilike(f"%{q}%"))

    rows = db.execute(stmt.order_by(Dish.popularity_score.desc())).all()
    u_lat, u_lng, u_city = get_user_location_context(db, current_user, lat, lng)
    excluded = {a.strip().lower() for a in exclude_allergens} if exclude_allergens else set()

    results: list[DishOut] = []
    for dish, rest in rows:
        if excluded and ({a.lower() for a in (dish.allergens or [])} & excluded):
            continue
        if max_eta is not None:
            eta = calculate_eta_minutes(
                prep_time=dish.prep_time,
                rest_lat=rest.lat,
                rest_lng=rest.lng,
                user_lat=u_lat,
                user_lng=u_lng,
                user_city=u_city,
                rest_city=rest.city,
            )
            if eta > max_eta:
                continue
        results.append(DishOut.model_validate(dish))

    return results[offset : offset + limit]


@router.get("/cart", response_model=CartOut)
def get_cart(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    cart = get_or_create_cart(db, current_user.id)
    return _serialize_cart(cart)


@router.post("/cart/items", response_model=CartOut)
def add_cart_item(
    req: CartItemAddRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    try:
        cart = add_to_cart_service(
            db,
            current_user,
            restaurant_id=req.restaurant_id,
            dish_id=req.dish_id,
            quantity=req.quantity,
            enforce_policy=False,
        )
    except PolicyViolationError as exc:
        _raise_http(exc)
    return _serialize_cart(cart)


@router.patch("/cart/items/{item_id}", response_model=CartOut)
def update_cart_item(
    item_id: str,
    req: CartItemUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    cart = get_or_create_cart(db, current_user.id)
    item = db.execute(
        select(CartItem)
        .join(Cart, CartItem.cart_id == Cart.id)
        .where(CartItem.id == item_id, Cart.user_id == current_user.id)
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    if req.quantity == 0:
        db.delete(item)
    else:
        item.quantity = req.quantity

    db.flush()
    remaining = db.execute(select(CartItem).where(CartItem.cart_id == cart.id)).scalars().all()
    if not remaining:
        cart.restaurant_id = None

    cart.version += 1
    cart.updated_at = utcnow()
    invalidate_pending_confirmations(db, cart.id)
    db.commit()
    cart = get_or_create_cart(db, current_user.id)
    return _serialize_cart(cart)


@router.delete("/cart/items/{item_id}", response_model=CartOut)
def delete_cart_item(
    item_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    cart = get_or_create_cart(db, current_user.id)
    item = db.execute(
        select(CartItem)
        .join(Cart, CartItem.cart_id == Cart.id)
        .where(CartItem.id == item_id, Cart.user_id == current_user.id)
    ).scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cart item not found")

    db.delete(item)
    db.flush()
    remaining = db.execute(select(CartItem).where(CartItem.cart_id == cart.id)).scalars().all()
    if not remaining:
        cart.restaurant_id = None

    cart.version += 1
    cart.updated_at = utcnow()
    invalidate_pending_confirmations(db, cart.id)
    db.commit()
    cart = get_or_create_cart(db, current_user.id)
    return _serialize_cart(cart)


@router.delete("/cart", response_model=CartOut)
def clear_cart(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    cart = get_or_create_cart(db, current_user.id)
    for item in list(cart.items):
        db.delete(item)
    cart.restaurant_id = None
    cart.version += 1
    cart.updated_at = utcnow()
    invalidate_pending_confirmations(db, cart.id)
    db.commit()
    cart = get_or_create_cart(db, current_user.id)
    return _serialize_cart(cart)


@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def place_order(
    req: OrderCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    try:
        order = place_order_service(
            db,
            current_user,
            confirmation_id=req.confirmation_id if req else None,
            budget_confirmed=True,
            lat=req.lat if req else None,
            lng=req.lng if req else None,
            require_confirmation=bool(req and req.confirmation_id),
        )
    except PolicyViolationError as exc:
        _raise_http(exc)
    return OrderOut.model_validate(order)


@router.get("/orders", response_model=list[OrderOut])
def list_orders(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[OrderOut]:
    from app.models import Order
    from sqlalchemy.orm import selectinload

    orders = db.execute(
        select(Order)
        .where(Order.user_id == current_user.id)
        .options(selectinload(Order.items), selectinload(Order.status_events))
        .order_by(Order.created_at.desc())
    ).scalars().all()
    return [OrderOut.model_validate(o) for o in orders]


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    try:
        order = track_order_service(db, current_user, order_id)
    except PolicyViolationError as exc:
        _raise_http(exc)
    return OrderOut.model_validate(order)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel_order(
    order_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    try:
        order = cancel_order_service(db, current_user, order_id)
    except PolicyViolationError as exc:
        _raise_http(exc)
    return OrderOut.model_validate(order)
