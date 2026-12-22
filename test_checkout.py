from concurrent.futures import ThreadPoolExecutor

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
    with TestClient(app) as c:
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
