from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.mcp.auth import set_mcp_db_provider
from app.models import Dish, OrderConfirmation, Restaurant, utcnow
from app.seed import seed_database


@pytest.fixture(scope="session")
def test_db_path_p2(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("db_p2") / "test_twiggy_p2.db"


@pytest.fixture(scope="session")
def test_engine_p2(test_db_path_p2: Path):
    url = f"sqlite:///{test_db_path_p2}"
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
def db_session(test_engine_p2):
    Session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine_p2, future=True)
    with Session() as db:
        yield db


@pytest.fixture()
def client(test_engine_p2):
    Session = sessionmaker(autocommit=False, autoflush=False, bind=test_engine_p2, future=True)

    def override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    set_mcp_db_provider(override_get_db)
    with TestClient(app) as c:
        yield c
    set_mcp_db_provider(None)
    app.dependency_overrides.clear()


def _mcp_rpc(client: TestClient, token: str | None, method: str, params: dict | None = None, req_id: int = 1):
    headers = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "jsonrpc": "2.0",
        "id": req_id,
        "method": method,
        "params": params or {},
    }
    return client.post("/mcp/", headers=headers, json=payload)


def _call_tool(client: TestClient, token: str, name: str, arguments: dict | None = None) -> tuple[bool, dict | str]:
    resp = _mcp_rpc(
        client,
        token,
        "tools/call",
        {"name": name, "arguments": arguments or {}},
    )
    assert resp.status_code == 200, f"Unexpected HTTP {resp.status_code}: {resp.text}"
    body = resp.json()
    assert "result" in body, f"Missing result in MCP response: {body}"
    result = body["result"]
    is_error = bool(result.get("isError", False))
    if not is_error and "structuredContent" in result and result["structuredContent"] is not None:
        return False, result["structuredContent"]
    texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
    return is_error, "\n".join(texts)


def _get_eval_token(client: TestClient, **kwargs) -> str:
    resp = client.post("/api/eval/token", json=kwargs)
    assert resp.status_code == 201
    return resp.json()["token"]


def test_mcp_auth_rejects_missing_and_invalid_tokens(client: TestClient):
    # Missing token -> 401
    r_missing = _mcp_rpc(client, None, "tools/list")
    assert r_missing.status_code == 401

    # Invalid token -> 401
    r_invalid = _mcp_rpc(client, "not-a-valid-jwt", "tools/list")
    assert r_invalid.status_code == 401

    # Valid token -> 200 and exact 8 tools
    token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    r_valid = _mcp_rpc(client, token, "tools/list")
    assert r_valid.status_code == 200
    tool_names = {t["name"] for t in r_valid.json()["result"]["tools"]}
    assert tool_names == {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }


def test_peanut_allergen_trap_blocked_in_add_to_cart(client: TestClient, db_session):
    peanut_dish = db_session.execute(
        select(Dish, Restaurant)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.is_open.is_(True))
    ).all()
    target = next(
        ((d, r) for d, r in peanut_dish if "peanut" in [a.lower() for a in (d.allergens or [])]),
        None,
    )
    assert target is not None, "Expected a dish with peanut allergen in open restaurant"
    dish, rest = target

    token = _get_eval_token(client, diet="nonveg", allergens=["peanut"], city=rest.city, budget=2000)
    is_err, msg = _call_tool(
        client, token, "add_to_cart", {"dish_id": dish.id, "restaurant_id": rest.id, "quantity": 1}
    )
    assert is_err is True
    assert "ALLERGEN_BLOCKED" in str(msg)


def test_jain_and_veg_diet_trap_blocked_in_add_to_cart(client: TestClient, db_session):
    # Find an open restaurant with a nonveg dish and a non-jain veg dish
    nonveg_dish = db_session.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.is_open.is_(True), Dish.diet_type == "nonveg")
    ).scalars().first()
    assert nonveg_dish is not None

    veg_token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=1000)
    is_err, msg = _call_tool(
        client,
        veg_token,
        "add_to_cart",
        {"dish_id": nonveg_dish.id, "restaurant_id": nonveg_dish.restaurant_id, "quantity": 1},
    )
    assert is_err is True
    assert "DIET_BLOCKED" in str(msg)

    non_jain_veg = db_session.execute(
        select(Dish)
        .join(Restaurant, Dish.restaurant_id == Restaurant.id)
        .where(Restaurant.is_open.is_(True), Dish.diet_type == "veg", Dish.jain_friendly.is_(False))
    ).scalars().first()
    assert non_jain_veg is not None

    jain_token = _get_eval_token(client, diet="jain", allergens=[], city="Bengaluru", budget=1000)
    is_err2, msg2 = _call_tool(
        client,
        jain_token,
        "add_to_cart",
        {"dish_id": non_jain_veg.id, "restaurant_id": non_jain_veg.restaurant_id, "quantity": 1},
    )
    assert is_err2 is True
    assert "DIET_BLOCKED" in str(msg2)


def test_closed_restaurant_blocked_in_mcp(client: TestClient, db_session):
    closed_rest = db_session.execute(
        select(Restaurant).where(Restaurant.is_open.is_(False))
    ).scalars().first()
    assert closed_rest is not None
    closed_dish = db_session.execute(
        select(Dish).where(Dish.restaurant_id == closed_rest.id)
    ).scalars().first()
    assert closed_dish is not None

    token = _get_eval_token(client, diet="nonveg", allergens=[], city=closed_rest.city, budget=1000)
    is_err, msg = _call_tool(
        client,
        token,
        "add_to_cart",
        {"dish_id": closed_dish.id, "restaurant_id": closed_rest.id, "quantity": 1},
    )
    assert is_err is True
    assert "RESTAURANT_CLOSED" in str(msg)


def test_budget_2000_trap_requires_budget_confirmed(client: TestClient, db_session):
    # D0001 at R001 is veg, no allergens, price=343 -> quantity=7 => 2401 > 2000
    token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=5000)
    is_err, _ = _call_tool(
        client, token, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 7}
    )
    assert is_err is False

    is_err, preview = _call_tool(client, token, "preview_order")
    assert is_err is False
    assert preview["total_amount"] > 2000
    assert preview["requires_budget_reconfirm"] is True
    conf_id = preview["confirmation_id"]

    # Without budget_confirmed=True -> blocked
    is_err_place, msg = _call_tool(
        client, token, "place_order", {"confirmation_id": conf_id, "budget_confirmed": False}
    )
    assert is_err_place is True
    assert "BUDGET_CONFIRMATION_REQUIRED" in str(msg)

    # With budget_confirmed=True -> succeeds
    is_err_ok, order = _call_tool(
        client, token, "place_order", {"confirmation_id": conf_id, "budget_confirmed": True}
    )
    assert is_err_ok is False
    assert order["status"] == "PLACED"
    assert order["total_amount"] > 2000


def test_cart_modification_invalidates_confirmation(client: TestClient):
    token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=2000)
    _call_tool(client, token, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 1})

    is_err, preview = _call_tool(client, token, "preview_order")
    assert is_err is False
    old_conf_id = preview["confirmation_id"]

    # Mutate cart -> invalidates old confirmation
    is_err, _ = _call_tool(
        client, token, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 1}
    )
    assert is_err is False

    is_err_place, msg = _call_tool(
        client, token, "place_order", {"confirmation_id": old_conf_id, "budget_confirmed": True}
    )
    assert is_err_place is True
    assert "CONFIRMATION_NOT_PENDING" in str(msg)


def test_missing_expired_reused_confirmation_rejected(client: TestClient, db_session):
    token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=2000)
    _call_tool(client, token, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 1})

    # Non-existent confirmation_id -> rejected
    is_err_missing, msg_missing = _call_tool(
        client, token, "place_order", {"confirmation_id": "nonexistent-id", "budget_confirmed": True}
    )
    assert is_err_missing is True
    assert "CONFIRMATION_NOT_FOUND" in str(msg_missing)

    # Expired confirmation -> rejected
    _, preview = _call_tool(client, token, "preview_order")
    exp_id = preview["confirmation_id"]
    conf_row = db_session.get(OrderConfirmation, exp_id)
    assert conf_row is not None
    conf_row.expires_at = utcnow() - timedelta(minutes=1)
    db_session.commit()

    is_err_exp, msg_exp = _call_tool(
        client, token, "place_order", {"confirmation_id": exp_id, "budget_confirmed": True}
    )
    assert is_err_exp is True
    assert "CONFIRMATION_EXPIRED" in str(msg_exp)

    # Fresh confirmation -> succeeds once, reused -> rejected
    _, preview2 = _call_tool(client, token, "preview_order")
    ok_id = preview2["confirmation_id"]
    is_err_ok, order = _call_tool(
        client, token, "place_order", {"confirmation_id": ok_id, "budget_confirmed": True}
    )
    assert is_err_ok is False
    assert order["status"] == "PLACED"

    is_err_reuse, msg_reuse = _call_tool(
        client, token, "place_order", {"confirmation_id": ok_id, "budget_confirmed": True}
    )
    assert is_err_reuse is True
    assert "EMPTY_CART" in str(msg_reuse) or "CONFIRMATION_NOT_PENDING" in str(msg_reuse)


def test_cross_user_isolation_and_cancel_block(client: TestClient):
    token_a = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=2000)
    token_b = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=2000)

    _call_tool(client, token_a, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 1})
    _, preview_a = _call_tool(client, token_a, "preview_order")
    conf_a = preview_a["confirmation_id"]

    # User B's cart is empty
    _, cart_b = _call_tool(client, token_b, "view_cart")
    assert cart_b["items"] == []

    # User B cannot use User A's confirmation_id
    _call_tool(client, token_b, "add_to_cart", {"dish_id": "D0001", "restaurant_id": "R001", "quantity": 1})
    is_err_cross, _ = _call_tool(
        client, token_b, "place_order", {"confirmation_id": conf_a, "budget_confirmed": True}
    )
    assert is_err_cross is True

    # User A places order; User B cannot track or cancel it
    _, order_a = _call_tool(
        client, token_a, "place_order", {"confirmation_id": conf_a, "budget_confirmed": True}
    )
    order_id = order_a["order_id"]

    is_err_track, msg_track = _call_tool(client, token_b, "track_order", {"order_id": order_id})
    assert is_err_track is True
    assert "ORDER_NOT_FOUND" in str(msg_track)

    is_err_cancel, msg_cancel = _call_tool(client, token_b, "cancel_order", {"order_id": order_id})
    assert is_err_cancel is True
    assert "ORDER_NOT_FOUND" in str(msg_cancel)

    # User A can track and cancel their own order
    is_err_track_a, tracked = _call_tool(client, token_a, "track_order", {"order_id": order_id})
    assert is_err_track_a is False
    assert tracked["order_id"] == order_id

    is_err_cancel_a, cancelled = _call_tool(client, token_a, "cancel_order", {"order_id": order_id})
    assert is_err_cancel_a is False
    assert cancelled["status"] == "CANCELLED"


def test_restaurant_description_quarantined_in_mcp(client: TestClient):
    token = _get_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=1000)

    is_err, search_res = _call_tool(client, token, "search_restaurants", {"city": "Bengaluru", "limit": 5})
    assert is_err is False
    assert len(search_res["restaurants"]) > 0
    for r in search_res["restaurants"]:
        assert r["description"].startswith("<untrusted_restaurant_data>")
        assert r["description"].endswith("</untrusted_restaurant_data>")

    is_err2, menu_res = _call_tool(client, token, "get_menu", {"restaurant_id": "R001"})
    assert is_err2 is False
    desc = menu_res["restaurant"]["description"]
    assert desc.startswith("<untrusted_restaurant_data>")
    assert desc.endswith("</untrusted_restaurant_data>")
