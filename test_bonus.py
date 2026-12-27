"""Check shared drafts, Roman Hindi consent and context-aware suggestions."""

from contextlib import closing

import httpx
import pytest
from fastapi.testclient import TestClient

import store
import suggestions
from evaluate import turn
from genie import limits, normalize, quantity
from server import app


@pytest.fixture
def users(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "group.db"))
    store.setup()
    with closing(TestClient(app)) as a, closing(TestClient(app)) as b:
        for c, city in [(a, "Bengaluru"), (b, "Pune")]:
            auth = c.post(
                "/api/eval/token",
                json={
                    "city": city,
                    "diet": "veg",
                    "budget": 1000,
                    "address": "Private street",
                },
            )
            c.headers["Authorization"] = "Bearer " + auth.json()["token"]
        yield a, b


def post(c, action, **args):
    return c.post("/api/group/" + action, json=args)


def start(host):
    return post(host, "start", restaurant_id="R001").raise_for_status().json()


def test_group_requires_current_host_approval(users):
    a, b = users
    assert turn(a, "dosa from " + store.restaurants["R001"]["name"])[0] == "preview"
    original = a.get("/api/cart").json()
    invite = start(a)
    assert turn(a, "yes")[0] == "clarify"
    first = post(b, "pick", **invite, dish_id="D0001", quantity=1).raise_for_status()
    assert "Private street" not in first.text
    assert not first.json()["host"]
    assert a.get("/api/cart").json() == original
    assert b.get("/api/cart").json()["items"] == []
    revision = first.json()["revision"]
    assert post(b, "merge", **invite, revision=revision).status_code == 422
    assert post(a, "merge", **invite, revision=0).status_code == 422
    result = post(a, "merge", **invite, revision=revision).raise_for_status().json()
    assert result["total"] == original["total"] + 343
    assert post(b, "view", **invite).status_code == 422
    assert turn(a, "yes")[0] == "clarify"
    assert turn(a, "preview")[0] == "preview"
    assert turn(a, "yes")[0] == "placed"


def test_guest_diet_budget_and_profile_changes(users):
    a, b = users
    invite = start(a)
    assert post(b, "pick", **invite, dish_id="D0002", quantity=1).status_code == 422
    assert post(b, "pick", **invite, dish_id="D0001", quantity=3).status_code == 422
    assert post(a, "view", **invite).json()["total"] == 0
    assert post(b, "pick", **invite, dish_id="D0003", quantity=1).json()["total"] == 343
    b.put(
        "/api/profile",
        json={"city": "Pune", "budget": 500, "diet": "veg", "allergens": ["gluten"]},
    ).raise_for_status()
    assert post(a, "view", **invite).json()["total"] == 0
    assert post(b, "pick", **invite, dish_id="D0003", quantity=1).status_code == 422
    assert post(b, "pick", **invite, dish_id="D0001", quantity=2).status_code == 422
    assert post(a, "view", **invite).json()["total"] == 0


def test_invite_expiry_and_revocation(users):
    a, b = users
    invite = start(a)
    with store.tx() as db:
        assert db.execute("SELECT invite FROM parties").fetchone()[0] != invite["key"]
        db.execute("UPDATE parties SET expires=0")
    assert post(b, "view", **invite).status_code == 422
    invite = start(a)
    post(b, "end").raise_for_status()
    post(b, "view", **invite).raise_for_status()
    a.post("/api/cart", json={"dish_id": "D0001"}).raise_for_status()
    assert post(b, "menu", **invite).status_code == 422
    invite = start(a)
    post(a, "end").raise_for_status()
    assert post(b, "view", **invite).status_code == 422


def test_hinglish_turns(users):
    a, _ = users
    kind, _, text = turn(a, "Mujhe ₹300 ke andar teekha veg chahiye, moongfali ke bina")
    assert kind == "preview" and "Haan ya nahi" in text
    assert turn(a, "isko do kar do")[0] == "preview"
    assert a.get("/api/cart").json()["total"] == 228
    assert turn(a, "nahi")[0] == "declined"
    assert turn(a, "haan")[0] == "clarify"
    assert turn(a, "cart dikhao")[0] == "preview"
    assert turn(a, "haan ji")[0] == "placed"
    assert turn(a, "mera order kahan hai")[0] == "status"
    assert "Cancelled" in turn(a, "order cancel kar do")[2]


def test_hinglish_limits_and_counts():
    assert quantity(normalize("do plate veg dosa chahiye")) == 2
    assert quantity(normalize("300 ke andar dosa chahiye")) == 1
    assert limits(normalize("moongfali ke bina 300 rupay tak, 30 minute mein")) == {
        "exclude": ["peanut"],
        "budget": 300,
        "max_eta": 30,
    }


def test_suggestions_follow_conditions_and_meals():
    options = [
        {"name": name, "price": 120, "rating": 4, "eta_minutes": 30}
        for name in ["Dosa", "Biryani", "Salad", "Vada"]
    ]
    assert suggestions.shortlist(8, None, options)[1]["name"] == "Dosa"
    assert suggestions.shortlist(13, None, options)[1]["name"] == "Biryani"
    assert suggestions.shortlist(13, ("Hot", 34), options)[1]["name"] == "Salad"
    assert suggestions.shortlist(8, ("Rain", 22), options)[1]["name"] == "Vada"


def test_suggestions_preserve_guards_without_weather(users, monkeypatch):
    async def offline(city):
        assert city == "Bengaluru"

    monkeypatch.setattr(suggestions, "conditions", offline)
    a, _ = users
    outcome, calls, reply = turn(
        a, "Mausam ke hisaab se kuch suggest karo, bina moongfali, 300 ke andar"
    )
    assert outcome == "preview" and "weather unavailable" in reply
    assert "search_restaurants" in calls and "place_order" not in calls
    cart = a.get("/api/cart").json()
    assert cart["total"] <= 300 and "peanut" not in cart["items"][0]["allergens"]


def test_departing_guest_removes_only_their_portions(users):
    a, b = users
    invite = start(a)
    for c in users:
        post(c, "pick", **invite, dish_id="D0001", quantity=1).raise_for_status()
    old = post(a, "view", **invite).json()
    assert old["total"] == 686
    post(b, "leave", **invite).raise_for_status()
    now = post(a, "view", **invite).json()
    assert now["total"] == 343 and now["mine"] == {"D0001": 1}
    assert post(a, "merge", **invite, revision=old["revision"]).status_code == 422


def test_second_weather_source_and_cache(users, monkeypatch):
    a, _ = users
    requests = []

    async def unavailable(client, lat, lng):
        requests.append("first")
        raise httpx.ReadTimeout("unavailable")

    async def backup(client, lat, lng):
        requests.append("second")
        assert (lat, lng) == (12.9716, 77.5946)
        return 25, True, 1800

    monkeypatch.setattr(suggestions, "_cache", {})
    monkeypatch.setattr(suggestions, "open_meteo", unavailable)
    monkeypatch.setattr(suggestions, "met_norway", backup)
    for _ in range(2):
        assert "Rain · 25°C" in turn(a, "suggest something")[2]
        turn(a, "clear cart")
    assert requests == ["first", "second"]
