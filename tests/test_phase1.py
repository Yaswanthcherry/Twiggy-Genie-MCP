from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import Dish, OrderStatus, Restaurant, User
from app.seed import seed_database
from app.services.eta import CITY_CENTER_COORDS, calculate_eta_minutes, haversine_km
from app.services.order_simulator import advance_orders_once


@pytest.fixture(scope="session")
def test_db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("db") / "test_twiggy.db"


@pytest.fixture(scope="session")
def test_engine(test_db_path: Path):
    url = f"sqlite:///{test_db_path}"
    eng = create_engine(url, connect_args={"check_same_thread": False}, future=True)

    @event.listens_for(eng, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=eng, future=True)
    with Session() as db:
        seed_database(db)
    yield eng
    eng.dispose()


@pytest.fixture()
def db_session(test_engine):
    Session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, future=True)
    with Session() as db:
        yield db


@pytest.fixture()
def client(test_engine):
    Session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine, future=True)

    def override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_dataset_seed_counts_and_dish_keying(db_session):
    rest_count = db_session.scalar(select(func.count()).select_from(Restaurant))
    dish_count = db_session.scalar(select(func.count()).select_from(Dish))
    assert rest_count == 120
    assert dish_count == 3000

    # D0003 and D0004 share the same name ("Rava Upma") in R001, keyed strictly by dish_id + restaurant_id
    d3 = db_session.execute(
        select(Dish).where(Dish.id == "D0003", Dish.restaurant_id == "R001")
    ).scalar_one()
    d4 = db_session.execute(
        select(Dish).where(Dish.id == "D0004", Dish.restaurant_id == "R001")
    ).scalar_one()
    assert d3.name == d4.name == "Rava Upma"
    assert d3.price != d4.price


def test_eval_token_isolation(client: TestClient, db_session):
    resp1 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 400},
    )
    assert resp1.status_code == 201
    token1 = resp1.json()["token"]
    assert isinstance(token1, str) and len(token1) > 10

    resp2 = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Mumbai", "budget": 800},
    )
    assert resp2.status_code == 201
    token2 = resp2.json()["token"]
    assert token1 != token2

    h1 = {"Authorization": f"Bearer {token1}"}
    h2 = {"Authorization": f"Bearer {token2}"}

    p1 = client.get("/api/me/profile", headers=h1).json()
    p2 = client.get("/api/me/profile", headers=h2).json()
    assert p1["user_id"] != p2["user_id"]
    assert p1["city"] == "Bengaluru"
    assert p1["diet"] == "veg"
    assert p1["allergens"] == ["peanut"]
    assert p1["default_budget"] == 400
    assert p2["city"] == "Mumbai"

    # User 1 adds item to cart; User 2's cart must remain empty and isolated
    add_resp = client.post(
        "/api/cart/items",
        headers=h1,
        json={"restaurant_id": "R001", "dish_id": "D0001", "quantity": 1},
    )
    assert add_resp.status_code == 200
    item_id = add_resp.json()["items"][0]["id"]

    cart2 = client.get("/api/cart", headers=h2).json()
    assert cart2["items"] == []

    # User 2 cannot mutate User 1's cart item
    cross_patch = client.patch(
        f"/api/cart/items/{item_id}",
        headers=h2,
        json={"quantity": 5},
    )
    assert cross_patch.status_code == 404


def test_auth_signup_and_login(client: TestClient):
    signup = client.post(
        "/api/auth/signup",
        json={
            "email": "alice@example.com",
            "password": "secretpassword",
            "city": "Delhi",
            "diet": "veg",
        },
    )
    assert signup.status_code == 201
    assert "token" in signup.json()

    login = client.post(
        "/api/auth/login",
        json={"email": "alice@example.com", "password": "secretpassword"},
    )
    assert login.status_code == 200
    token = login.json()["token"]

    prof = client.get("/api/me/profile", headers={"Authorization": f"Bearer {token}"})
    assert prof.status_code == 200
    assert prof.json()["city"] == "Delhi"


def test_cart_version_incrementing(client: TestClient):
    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    c0 = client.get("/api/cart", headers=headers).json()
    v0 = c0["version"]

    c1 = client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": "R001", "dish_id": "D0001", "quantity": 1},
    ).json()
    assert c1["version"] == v0 + 1
    item_id = c1["items"][0]["id"]

    c2 = client.patch(
        f"/api/cart/items/{item_id}",
        headers=headers,
        json={"quantity": 3},
    ).json()
    assert c2["version"] == v0 + 2
    assert c2["items"][0]["quantity"] == 3

    c3 = client.delete(f"/api/cart/items/{item_id}", headers=headers).json()
    assert c3["version"] == v0 + 3
    assert c3["items"] == []

    # Add again and clear cart
    c4 = client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": "R001", "dish_id": "D0003", "quantity": 1},
    ).json()
    assert c4["version"] == v0 + 4

    c5 = client.delete("/api/cart", headers=headers).json()
    assert c5["version"] == v0 + 5
    assert c5["items"] == []
    assert c5["restaurant_id"] is None


def test_closed_restaurant_blocking(client: TestClient, db_session):
    closed_rest = db_session.execute(
        select(Restaurant).where(Restaurant.is_open.is_(False))
    ).scalars().first()
    assert closed_rest is not None, "Expected at least one closed restaurant in dataset"

    closed_dish = db_session.execute(
        select(Dish).where(Dish.restaurant_id == closed_rest.id)
    ).scalars().first()
    assert closed_dish is not None

    token = client.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": closed_rest.city, "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Adding from closed restaurant is blocked
    resp = client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": closed_rest.id, "dish_id": closed_dish.id, "quantity": 1},
    )
    assert resp.status_code == 400
    assert "closed" in resp.json()["detail"].lower()

    # Also verify order placement is blocked if a restaurant closes after add-to-cart
    open_rest = db_session.get(Restaurant, "R001")
    assert open_rest is not None and open_rest.is_open is True
    add_ok = client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": "R001", "dish_id": "D0001", "quantity": 1},
    )
    assert add_ok.status_code == 200

    open_rest.is_open = False
    db_session.commit()
    try:
        order_resp = client.post("/api/orders", headers=headers, json={})
        assert order_resp.status_code == 400
        assert "closed" in order_resp.json()["detail"].lower()
    finally:
        open_rest.is_open = True
        db_session.commit()


def test_eta_calculation_and_city_fallback(client: TestClient, db_session):
    r001 = db_session.get(Restaurant, "R001")
    assert r001 is not None

    # Exact coordinates
    eta_exact = calculate_eta_minutes(
        prep_time=15,
        rest_lat=r001.lat,
        rest_lng=r001.lng,
        user_lat=r001.lat,
        user_lng=r001.lng,
    )
    assert eta_exact == 15 + 5  # min 5 min travel

    # City-center fallback when user has no lat/lng
    center_lat, center_lng = CITY_CENTER_COORDS["bengaluru"]
    expected_dist = haversine_km(r001.lat, r001.lng, center_lat, center_lng)
    expected_eta = r001.prep_time_base + max(5, round(expected_dist * 3.0))

    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    menu_resp = client.get("/api/restaurants/R001/menu", headers=headers)
    assert menu_resp.status_code == 200
    assert menu_resp.json()["restaurant"]["eta_minutes"] == expected_eta


def test_commerce_filters_and_order_simulator(client: TestClient, db_session):
    token = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["gluten"], "city": "Bengaluru", "budget": 1000},
    ).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Search restaurants with filters
    rests = client.get(
        "/api/restaurants",
        headers=headers,
        params={"city": "Bengaluru", "cuisine": "South Indian", "min_rating": 4.0, "max_eta": 60},
    )
    assert rests.status_code == 200
    data = rests.json()
    assert len(data) >= 1
    assert all(r["city"] == "Bengaluru" and r["rating"] >= 4.0 and r["eta_minutes"] <= 60 for r in data)

    # Menu filter excluding allergens
    menu = client.get(
        "/api/restaurants/R001/menu",
        headers=headers,
        params={"veg_type": "veg", "exclude_allergens": ["gluten"]},
    )
    assert menu.status_code == 200
    for d in menu.json()["dishes"]:
        assert d["diet_type"] == "veg"
        assert "gluten" not in [a.lower() for a in d["allergens"]]

    # Add D0001 and place order
    client.post(
        "/api/cart/items",
        headers=headers,
        json={"restaurant_id": "R001", "dish_id": "D0001", "quantity": 2},
    )
    order_resp = client.post("/api/orders", headers=headers, json={})
    assert order_resp.status_code == 201
    order = order_resp.json()
    assert order["status"] == OrderStatus.PLACED.value
    assert len(order["items"]) == 1
    assert order["items"][0]["dish_id"] == "D0001"
    assert len(order["status_events"]) == 1

    # Advance through lifecycle via simulator helper
    for expected in [
        OrderStatus.ACCEPTED.value,
        OrderStatus.PREPARING.value,
        OrderStatus.OUT_FOR_DELIVERY.value,
        OrderStatus.DELIVERED.value,
    ]:
        advance_orders_once(db_session)
        refreshed = client.get(f"/api/orders/{order['id']}", headers=headers).json()
        assert refreshed["status"] == expected

    final_order = client.get(f"/api/orders/{order['id']}", headers=headers).json()
    assert len(final_order["status_events"]) == 5
