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
    kind, calls, _ = turn(guest, "spicy veg under 600 in 30 minutes")
    assert kind == "preview" and "place_order" not in calls
    item = guest.get("/api/cart").json()["items"][0]
    assert item["price"] <= 600 and item["eta_minutes"] <= 30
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


def test_quantity_and_direct_edits_respect_chat_limit(guest):
    assert turn(guest, "spicy veg under 300 in 30 minutes")[0] == "preview"
    original = guest.get("/api/cart").json()
    assert original["budget"] == 300 and original["total"] * 2 > 300
    assert turn(guest, "make it two")[0] == "blocked"
    assert (
        guest.post(
            "/api/cart", json={"dish_id": original["items"][0]["dish_id"]}
        ).status_code
        == 422
    )
    assert guest.get("/api/cart").json() == original
    assert turn(guest, "yes")[0] == "clarify"
    assert turn(guest, "clear cart")[0] == "cleared"
    assert guest.get("/api/cart").json()["budget"] == 3000


def test_cart_keeps_allergy_exclusions_on_followup(guest):
    from genie import limits

    assert set(limits("veg without dairy, no nuts")["exclude"]) == {
        "dairy",
        "peanut",
        "tree_nut",
    }
    assert turn(guest, "a veg dinner without dairy, no nuts")[0] == "preview"
    assert turn(guest, "swap for something less spicy")[0] in [
        "preview",
        "unavailable",
        "clarify",
    ]
    for item in guest.get("/api/cart").json()["items"]:
        assert not set(item["allergens"]) & {"dairy", "peanut", "tree_nut"}


def test_specific_requests_do_not_silently_change(guest):
    assert turn(guest, "non-veg lunch")[0] == "refuse"
    assert turn(guest, "chicken from Chaat Hub 1")[0] == "unavailable"
    assert turn(guest, "lunch from Unknown Cafe")[0] == "clarify"
    assert not guest.get("/api/cart").json()["items"]


def test_quick_start_quantity_change_requires_a_new_preview(guest):
    # Same guest profile as a fresh browser. Guard the prices in the demo guide.
    profile = {"city": "Bengaluru", "diet": "veg", "allergens": [], "budget": 500}
    token = guest.post("/api/eval/token", json=profile).json()["token"]
    guest.headers["Authorization"] = "Bearer " + token
    for prompt, outcome, total in [
        ("Spicy veg under ₹300", "preview", 114),
        ("make it two", "preview", 228),
        ("make it three", "blocked", 228),
        ("yes", "clarify", 228),
        ("preview", "preview", 228),
        ("no", "declined", 228),
        ("clear cart", "cleared", 0),
    ]:
        kind, calls, _ = turn(guest, prompt)
        assert kind == outcome and "place_order" not in calls
        assert guest.get("/api/cart").json()["total"] == total
