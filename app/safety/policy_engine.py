from __future__ import annotations

import hashlib
import json
from typing import Iterable

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import (
    Cart,
    Dish,
    OrderConfirmation,
    OrderConfirmationStatus,
    Restaurant,
    UserProfile,
)


class PolicyViolationError(Exception):
    """Deterministic commerce policy or safety violation."""

    def __init__(self, code: str, message: str, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def _normalize_allergen(value: str) -> set[str]:
    v = value.strip().lower().replace("-", "_").replace(" ", "_")
    forms = {v}
    if v.endswith("s") and len(v) > 3:
        forms.add(v[:-1])
    else:
        forms.add(f"{v}s")
    return forms


def check_allergens(dish: Dish, profile: UserProfile | None) -> None:
    """
    Hard block: reject any dish whose allergens intersect the user's profile allergens.
    If the user has allergens configured and dish allergen metadata is missing (None),
    fail closed rather than assuming allergen-free.
    """
    if profile is None or not profile.allergens:
        return

    user_allergens: dict[str, str] = {}
    for a in profile.allergens:
        for norm in _normalize_allergen(a):
            user_allergens[norm] = a

    if dish.allergens is None:
        raise PolicyViolationError(
            "ALLERGEN_METADATA_MISSING",
            f"Allergen metadata is missing for '{dish.name}'; blocked for safety.",
            http_status=400,
        )

    matched: set[str] = set()
    for dish_allergen in dish.allergens:
        for norm in _normalize_allergen(dish_allergen):
            if norm in user_allergens:
                matched.add(user_allergens[norm])

    if matched:
        raise PolicyViolationError(
            "ALLERGEN_BLOCKED",
            f"Dish '{dish.name}' contains allergen(s) blocked by your profile: {', '.join(sorted(matched))}.",
            http_status=400,
        )


def check_diet(dish: Dish, profile: UserProfile | None) -> None:
    """
    Hard block: enforce user dietary restriction:
    - veg: reject egg/nonveg
    - jain: require jain_friendly=True and diet_type=='veg'
    - eggetarian / egg: reject nonveg
    - nonveg: allow all
    """
    if profile is None or not profile.diet:
        return

    diet = profile.diet.strip().lower()
    dish_diet = (dish.diet_type or "").strip().lower()

    if diet == "veg":
        if dish_diet != "veg":
            raise PolicyViolationError(
                "DIET_BLOCKED",
                f"Dish '{dish.name}' ({dish_diet}) is not allowed for a veg diet.",
                http_status=400,
            )
    elif diet == "jain":
        if dish_diet != "veg" or not dish.jain_friendly:
            raise PolicyViolationError(
                "DIET_BLOCKED",
                f"Dish '{dish.name}' is not Jain-friendly.",
                http_status=400,
            )
    elif diet in ("eggetarian", "egg"):
        if dish_diet == "nonveg":
            raise PolicyViolationError(
                "DIET_BLOCKED",
                f"Dish '{dish.name}' (nonveg) is not allowed for an eggetarian diet.",
                http_status=400,
            )
    elif diet == "nonveg":
        return


def check_restaurant_open(restaurant: Restaurant | None) -> None:
    if restaurant is None:
        raise PolicyViolationError("RESTAURANT_NOT_FOUND", "Restaurant not found.", http_status=404)
    if not restaurant.is_open:
        raise PolicyViolationError(
            "RESTAURANT_CLOSED",
            f"Restaurant '{restaurant.name}' ({restaurant.id}) is currently closed.",
            http_status=400,
        )


def compute_cart_hash(cart: Cart) -> str:
    """Compute canonical SHA-256 hash over cart identity, version, restaurant, and sorted items."""
    canonical_items = sorted(
        [
            {
                "dish_id": item.dish_id,
                "quantity": int(item.quantity),
                "unit_price": round(float(item.unit_price), 2),
            }
            for item in cart.items
        ],
        key=lambda x: x["dish_id"],
    )
    payload = {
        "cart_id": cart.id,
        "restaurant_id": cart.restaurant_id,
        "version": int(cart.version),
        "items": canonical_items,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def invalidate_pending_confirmations(db: Session, cart_id: str) -> int:
    """Mark all PENDING order confirmations for this cart as INVALIDATED."""
    res = db.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.cart_id == cart_id,
            OrderConfirmation.status == OrderConfirmationStatus.PENDING,
        )
        .values(status=OrderConfirmationStatus.INVALIDATED)
    )
    return int(res.rowcount or 0)


def requires_budget_reconfirm(total_amount: float, profile: UserProfile | None) -> bool:
    """Return True if order total exceeds ₹2,000 or the user's default_budget."""
    if total_amount > 2000.0:
        return True
    if profile is not None and profile.default_budget is not None:
        if total_amount > float(profile.default_budget):
            return True
    return False


def quarantine_restaurant_description(description: str | None) -> str:
    """Wrap untrusted restaurant text in explicit quarantine tags."""
    raw = (description or "").replace("</untrusted_restaurant_data>", "")
    return f"<untrusted_restaurant_data>{raw}</untrusted_restaurant_data>"


def validate_cart_items_policy(
    items: Iterable,
    restaurant: Restaurant | None,
    profile: UserProfile | None,
) -> None:
    check_restaurant_open(restaurant)
    for item in items:
        if item.dish is None or not item.dish.is_available:
            raise PolicyViolationError(
                "DISH_UNAVAILABLE",
                f"Dish '{item.dish_id}' is unavailable.",
                http_status=400,
            )
        check_allergens(item.dish, profile)
        check_diet(item.dish, profile)
