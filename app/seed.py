from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.models import Dish, Restaurant


EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000


def seed_database(db: Session, dataset_dir: str | Path | None = None) -> tuple[int, int]:
    """
    Seed restaurants and dishes from Twiggy dataset JSON files.
    Validates exact counts (120 restaurants, 3,000 dishes) and keys dishes strictly
    by (dish_id, restaurant_id). Idempotent: upserts existing records.
    """
    base_dir = Path(dataset_dir or settings.DATASET_DIR)
    restaurants_path = base_dir / "restaurants.json"
    dishes_path = base_dir / "dishes.json"

    if not restaurants_path.exists():
        raise FileNotFoundError(f"Missing restaurants dataset: {restaurants_path}")
    if not dishes_path.exists():
        raise FileNotFoundError(f"Missing dishes dataset: {dishes_path}")

    with restaurants_path.open("r", encoding="utf-8") as f:
        restaurants_raw = json.load(f)
    with dishes_path.open("r", encoding="utf-8") as f:
        dishes_raw = json.load(f)

    if len(restaurants_raw) != EXPECTED_RESTAURANTS:
        raise ValueError(
            f"Expected {EXPECTED_RESTAURANTS} restaurants, found {len(restaurants_raw)}"
        )
    if len(dishes_raw) != EXPECTED_DISHES:
        raise ValueError(
            f"Expected {EXPECTED_DISHES} dishes, found {len(dishes_raw)}"
        )

    # Precompute prep_time_base per restaurant from its dishes
    prep_by_restaurant: dict[str, list[int]] = defaultdict(list)
    seen_dish_keys: set[tuple[str, str]] = set()
    restaurant_ids = {r["id"] for r in restaurants_raw}

    for d in dishes_raw:
        dish_id = d["id"]
        rest_id = d["restaurant_id"]
        if rest_id not in restaurant_ids:
            raise ValueError(f"Dish {dish_id} references unknown restaurant_id {rest_id}")
        key = (dish_id, rest_id)
        if key in seen_dish_keys:
            raise ValueError(f"Duplicate (dish_id, restaurant_id) key: {key}")
        seen_dish_keys.add(key)
        prep_by_restaurant[rest_id].append(int(d["prep_minutes"]))

    for r in restaurants_raw:
        rest_id = r["id"]
        prep_list = prep_by_restaurant.get(rest_id, [])
        prep_base = round(sum(prep_list) / len(prep_list)) if prep_list else 15

        existing = db.get(Restaurant, rest_id)
        if existing is None:
            db.add(
                Restaurant(
                    id=rest_id,
                    name=r["name"],
                    city=r["city"],
                    cuisine=r["cuisine"],
                    description=r.get("description", ""),
                    rating=float(r["rating"]),
                    lat=float(r["lat"]),
                    lng=float(r["lng"]),
                    is_open=bool(r["is_open"]),
                    prep_time_base=prep_base,
                    open_hours=r.get("open_hours"),
                    price_band=int(r["price_band"]) if r.get("price_band") is not None else None,
                )
            )
        else:
            existing.name = r["name"]
            existing.city = r["city"]
            existing.cuisine = r["cuisine"]
            existing.description = r.get("description", "")
            existing.rating = float(r["rating"])
            existing.lat = float(r["lat"])
            existing.lng = float(r["lng"])
            existing.is_open = bool(r["is_open"])
            existing.prep_time_base = prep_base
            existing.open_hours = r.get("open_hours")
            existing.price_band = int(r["price_band"]) if r.get("price_band") is not None else None

    db.flush()

    for d in dishes_raw:
        dish_id = d["id"]
        rest_id = d["restaurant_id"]
        existing_dish = db.execute(
            select(Dish).where(Dish.id == dish_id, Dish.restaurant_id == rest_id)
        ).scalar_one_or_none()

        if existing_dish is None:
            db.add(
                Dish(
                    id=dish_id,
                    restaurant_id=rest_id,
                    name=d["name"],
                    price=float(d["price"]),
                    diet_type=d["veg_type"],
                    jain_friendly=bool(d["jain_friendly"]),
                    spice_level=int(d["spice_level"]),
                    allergens=list(d.get("allergens") or []),
                    prep_time=int(d["prep_minutes"]),
                    popularity_score=float(d["rating"]),
                    is_available=True,
                )
            )
        else:
            existing_dish.name = d["name"]
            existing_dish.price = float(d["price"])
            existing_dish.diet_type = d["veg_type"]
            existing_dish.jain_friendly = bool(d["jain_friendly"])
            existing_dish.spice_level = int(d["spice_level"])
            existing_dish.allergens = list(d.get("allergens") or [])
            existing_dish.prep_time = int(d["prep_minutes"])
            existing_dish.popularity_score = float(d["rating"])

    db.commit()

    rest_count = db.scalar(select(func.count()).select_from(Restaurant)) or 0
    dish_count = db.scalar(select(func.count()).select_from(Dish)) or 0
    if rest_count != EXPECTED_RESTAURANTS or dish_count != EXPECTED_DISHES:
        raise RuntimeError(
            f"Seed validation failed: got {rest_count} restaurants and {dish_count} dishes"
        )
    return rest_count, dish_count


def main() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        rest_count, dish_count = seed_database(db)
        print(f"Seeded {rest_count} restaurants and {dish_count} dishes successfully.")


if __name__ == "__main__":
    main()
