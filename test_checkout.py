from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import store as s
from catalogue import Profile
from server import app


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "orders.db"))
    s.setup()


def account(budget=500):
    return s.identify(
        s.register(Profile(diet="veg", city="Bengaluru", budget=budget))["token"]
    )


def test_cross_user():
    a, b = account(), account()
    s.update(a, "D0001")
    key = s.preview(a).confirmation_id
    assert not s.update(b, mode="view").items
    with pytest.raises(ValueError):
        s.place(b, key)
    order = s.place(a, key)
    with pytest.raises(ValueError):
        s.track(b, order.order_id)
    with pytest.raises(ValueError):
        s.track(b, order.order_id, True)
    assert s.track(a, order.order_id, True).status == "CANCELLED"


def test_stale():
    a = account()
    s.update(a, "D0001")
    cid = s.preview(a).confirmation_id
    s.update(a, "D0001", 1, "set")
    with pytest.raises(ValueError):
        s.place(a, cid)
    cid = s.preview(a).confirmation_id
    with s.tx() as db:
        db.execute("UPDATE users SET expires=0")
    with pytest.raises(ValueError):
        s.place(a, cid)


def test_challenge_expires_at_deadline_and_resets_on_new_preview(monkeypatch):
    uid = account(3000)
    s.update(uid, "D0001", 6)
    first = s.preview(uid)
    with pytest.raises(ValueError, match="Ask again"):
        s.place(uid, first.confirmation_id)
    monkeypatch.setattr(s.time, "time", lambda: first.expires_at)
    with pytest.raises(ValueError, match="invalid or expired"):
        s.place(uid, first.confirmation_id, True)
    second = s.preview(uid)
    assert second.confirmation_id != first.confirmation_id
    with pytest.raises(ValueError, match="Ask again"):
        s.place(uid, second.confirmation_id, True)
    s.change(uid, Profile(diet="veg", city="Pune", budget=3000))
    with pytest.raises(ValueError, match="invalid or expired"):
        s.place(uid, second.confirmation_id, True)
    with pytest.raises(ValueError, match="Order not found"):
        s.track(uid)


def test_race():
    a = account()
    s.update(a, "D0001")
    cid = s.preview(a).confirmation_id

    def once(_):
        try:
            return s.place(a, cid).status
        except ValueError:
            return "denied"

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(once, range(2))) == ["PLACED", "denied"]


def test_large():
    a = account(3000)
    s.update(a, "D0001", 6)
    cid = s.preview(a).confirmation_id
    with pytest.raises(ValueError, match="Ask again"):
        s.place(a, cid, True)
    assert s.place(a, cid, True).total == 2058


def test_restrictions():
    a = account()
    for key, n in [("D0001", 2), ("D0002", 1), ("unknown", 1)]:
        with pytest.raises(ValueError):
            s.update(a, key, n)
    assert not s.update(a, mode="view").items


def test_login():
    # The checkout transport test owns FastMCP's single lifespan.
    with closing(TestClient(app)) as c:
        body = {"username": "tester", "password": "temporary-sample"}
        assert (
            c.post(
                "/api/signup", json={**body, "profile": {"diet": "veg", "city": "Pune"}}
            ).status_code
            == 200
        )
        t = c.post("/api/login", json=body).json()["token"]
        assert c.get("/api/cart").status_code == 401
        assert c.post("/mcp").status_code == 401
        c.headers["Authorization"] = "Bearer " + t
        assert c.get("/api/profile").json()["city"] == "Pune"
        assert c.get("/api/restaurants?veg=true").status_code == 200
        assert c.post("/api/logout").status_code == 200
        assert c.get("/api/cart").status_code == 401


def test_mcp_and_http_require_boolean_second_approval():
    with TestClient(app) as c:
        token = c.post(
            "/api/eval/token", json={"diet": "veg", "city": "Bengaluru", "budget": 3000}
        ).json()["token"]
        c.headers["Authorization"] = "Bearer " + token

        def tool(name, **arguments):
            response = c.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
            assert response.status_code == 200
            return response.json()["result"]

        assert not tool("add_to_cart", dish_id="D0001", quantity=6)["isError"]
        cid = tool("preview_order")["structuredContent"]["confirmation_id"]
        challenge = tool("place_order", confirmation_id=cid)
        assert challenge["isError"] and "Ask again" in challenge["content"][0]["text"]
        for value in ("yes", "true", 1):
            args = {"confirmation_id": cid, "confirmed_again": value}
            assert tool("place_order", **args)["isError"]
            assert c.post("/api/orders", json=args).status_code == 422
        assert tool("view_cart")["structuredContent"]["total"] == 2058
        approved = {"confirmation_id": cid, "confirmed_again": True}
        assert (
            tool("place_order", **approved)["structuredContent"]["status"] == "PLACED"
        )
        assert c.post("/api/orders", json=approved).status_code == 422
        assert tool("place_order", **approved)["isError"]


def test_simulator_and_late_cancel(monkeypatch):
    uid = account()
    s.update(uid, "D0001")
    order = s.place(uid, s.preview(uid).confirmation_id)
    for i, expected in enumerate(s.STAGES):
        now = order.placed_at + i * s.STEP + 0.01
        monkeypatch.setattr(s.time, "time", lambda t=now: t)
        assert s.track(uid, order.order_id).status == expected
        if i >= 2:
            with pytest.raises(ValueError, match="window closed"):
                s.track(uid, order.order_id, True)


def test_decline_revokes_preview_at_storage_layer():
    uid = account()
    s.update(uid, "D0001")
    cid = s.preview(uid).confirmation_id
    s.chat_preview(uid, cid)
    s.chat_preview(uid, "")
    with pytest.raises(ValueError, match="invalid or expired"):
        s.place(uid, cid)
