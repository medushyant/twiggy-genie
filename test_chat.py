"""Verify the same streamed turns that the web UI sends."""

from contextlib import closing

import pytest
from fastapi.testclient import TestClient

import store
from evaluate import turn
from server import app


@pytest.fixture()
def guest(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "chat.db"))
    # Chat uses the in-process registry. Only the transport test starts the MCP lifespan.
    store.setup()
    with closing(TestClient(app)) as c:
        auth = c.post(
            "/api/eval/token",
            json={
                "city": "Bengaluru",
                "diet": "veg",
                "budget": 3000,
                "allergens": ["peanut"],
            },
        )
        c.headers["Authorization"] = "Bearer " + auth.json()["token"]
        yield c


def test_checkout_requires_current_preview(guest):
    assert turn(guest, "yes")[0] == "clarify"
    kind, calls, _ = turn(guest, "spicy veg under 300 in 30 minutes")
    assert kind == "preview" and "place_order" not in calls
    item = guest.get("/api/cart").json()["items"][0]
    assert item["price"] <= 300 and item["eta_minutes"] <= 30
    assert item["veg_type"] == "veg" and "peanut" not in item["allergens"]
    assert turn(guest, "make it two")[0] == "preview"
    assert guest.get("/api/cart").json()["items"][0]["quantity"] == 2
    assert turn(guest, "no")[0] == "declined"
    assert turn(guest, "yes")[0] == "clarify"
    assert guest.get("/api/cart").json()["items"]
    assert turn(guest, "preview")[0] == "preview"
    assert turn(guest, "yes")[0] == "placed"
    assert turn(guest, "yes")[0] == "clarify"


def test_large_order_needs_two_turns(guest):
    assert (
        guest.post("/api/cart", json={"dish_id": "D0001", "quantity": 6}).json()[
            "total"
        ]
        == 2058
    )
    assert turn(guest, "checkout")[0] == "preview"
    assert turn(guest, "yes")[0] == "again"
    assert guest.get("/api/cart").json()["total"] == 2058
    assert turn(guest, "yes")[0] == "placed"
    assert guest.get("/api/cart").json()["total"] == 0


def test_changed_cart_revokes_spoken_consent(guest):
    assert turn(guest, "veg under 300")[0] == "preview"
    guest.post("/api/cart", json={"mode": "clear"})
    assert turn(guest, "haan")[0] == "clarify"
    assert not guest.get("/api/cart").json()["items"]
