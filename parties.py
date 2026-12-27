"""Short-lived, single-kitchen group drafts. Only the host can import a draft."""

import json
import secrets
import time

from fastapi import APIRouter
from pydantic import BaseModel, Field

import store
from catalogue import Profile, dishes, restaurants


class Start(BaseModel):
    restaurant_id: str


class Invite(BaseModel):
    key: str = Field(pattern=r"^[A-Za-z0-9_-]{32}$")


class Pick(Invite):
    dish_id: str
    quantity: int = Field(strict=True, ge=0, le=100)


class Merge(Invite):
    revision: int = Field(strict=True, ge=0)


def active(db, key):
    room = db.execute(
        "SELECT * FROM parties WHERE invite=? AND expires>?",
        (store.digest(key), time.time()),
    ).fetchone()
    if not room:
        raise ValueError("This group link has expired or closed. Ask for a new invite.")
    return room


def kitchen_menu(db, room, uid):
    host = room["host"]
    p = Profile.model_validate_json(store.user(db, host)["profile"])
    guest = Profile.model_validate_json(store.user(db, uid)["profile"])
    # Delivery goes to the host. Never expose an address, profile or session.
    guest = guest.model_copy(update={"city": p.city, "lat": p.lat, "lng": p.lng})
    rules = store.constraints(db, host)
    restaurant = restaurants[room["kitchen"]]
    menu = store.menu(
        p,
        restaurant,
        store.Filter(
            max_price=rules.budget,
            max_eta=rules.max_eta,
            exclude=rules.exclude,
            veg=rules.veg or rules.jain,
            jain=rules.jain,
        ),
    )
    menu.dishes = [
        i
        for i in menu.dishes
        if not store.check(guest, dishes[i.dish_id]) and i.price <= guest.budget
    ]
    return menu


def draft(db, room, uid, merge=False):
    host = room["host"]
    u = store.user(db, host)
    p = Profile.model_validate_json(u["profile"])
    rules = store.constraints(db, host)
    combined = json.loads(u["cart"])
    mine, participants = {}, {}
    for row in db.execute(
        "SELECT * FROM picks WHERE invite=? ORDER BY rowid", (room["invite"],)
    ):
        dish, n, person = row["dish"], row["qty"], row["uid"]
        combined[dish] = combined.get(dish, 0) + n
        participants.setdefault(person, {})[dish] = n
        if person == uid:
            mine[dish] = n
    cart = store.snapshot(p, combined, rules)
    if merge:
        if not participants:
            raise ValueError("Add a dish to the group first.")
        # Check the latest dietary profiles again under the same write lock.
        for member, portions in participants.items():
            guest = Profile.model_validate_json(store.user(db, member)["profile"])
            store.snapshot(
                guest.model_copy(update={"city": p.city, "lat": p.lat, "lng": p.lng}),
                portions,
            )
        store.save_cart(db, host, combined, rules)
        return cart
    return {
        "host": uid == host,
        "kitchen": restaurants[room["kitchen"]]["name"],
        "city": p.city,
        "revision": room["revision"],
        "expires": room["expires"],
        "total": cart.total,
        "remaining": cart.budget - cart.total,
        "mine": mine,
        "people": len(participants),
        "items": [
            {"name": i.name, "quantity": i.quantity, "price": i.price}
            for i in cart.items
        ],
    }


def routes(actor):
    router = APIRouter(prefix="/api/group")

    @router.post("/start")
    def start(body: Start):
        uid = actor.get()
        key = secrets.token_urlsafe(24)
        with store.tx() as db:
            kitchen = restaurants.get(body.restaurant_id)
            u = store.user(db, uid)
            if (
                not kitchen
                or not kitchen["is_open"]
                or kitchen["city"] != json.loads(u["profile"])["city"]
            ):
                raise ValueError("Choose an open kitchen in your delivery city.")
            if any(
                dishes[k]["restaurant_id"] != kitchen["id"]
                for k in json.loads(u["cart"])
            ):
                raise ValueError(
                    "Start from your cart’s kitchen or clear the cart first."
                )
            db.execute("DELETE FROM parties WHERE expires<=?", (time.time(),))
            if db.execute("SELECT 1 FROM parties WHERE host=?", (uid,)).fetchone():
                raise ValueError(
                    "An invitation is already open. End it before starting another."
                )
            db.execute(
                "INSERT INTO parties(invite,host,kitchen,expires) VALUES(?,?,?,?)",
                (store.digest(key), uid, kitchen["id"], time.time() + 1800),
            )
            if not kitchen_menu(db, active(db, key), uid).dishes:
                raise ValueError("No matching dishes at this kitchen.")
            db.execute(
                "UPDATE users SET preview=null,chat_preview=null,extra=0 WHERE id=?",
                (uid,),
            )
        return {"key": key}

    @router.post("/view")
    def view(body: Invite):
        with store.tx(False) as db:
            room = active(db, body.key)
            return draft(db, room, actor.get())

    @router.post("/menu")
    def menu(body: Invite):
        with store.tx(False) as db:
            return kitchen_menu(db, active(db, body.key), actor.get())

    @router.post("/pick")
    def pick(body: Pick):
        uid = actor.get()
        with store.tx() as db:
            room = active(db, body.key)
            if body.quantity and not any(
                i.dish_id == body.dish_id for i in kitchen_menu(db, room, uid).dishes
            ):
                raise ValueError("Choose an eligible dish from this group menu.")
            args = (room["invite"], uid, body.dish_id)
            if body.quantity:
                db.execute(
                    "INSERT OR REPLACE INTO picks VALUES(?,?,?,?)",
                    (*args, body.quantity),
                )
            else:
                db.execute(
                    "DELETE FROM picks WHERE invite=? AND uid=? AND dish=?", args
                )
            db.execute(
                "UPDATE parties SET revision=revision+1 WHERE invite=?",
                (room["invite"],),
            )
            result = draft(db, active(db, body.key), uid)
            if (
                sum(dishes[k]["price"] * n for k, n in result["mine"].items())
                > json.loads(store.user(db, uid)["profile"])["budget"]
            ):
                raise ValueError("Your selections exceed your personal budget.")
            return result

    @router.post("/merge")
    def merge(body: Merge):
        with store.tx() as db:
            room = active(db, body.key)
            if room["host"] != actor.get():
                raise ValueError("Only the host can review the group order.")
            if body.revision != room["revision"]:
                raise ValueError(
                    "Someone changed a dish. Review the refreshed total and try again."
                )
            return draft(db, room, actor.get(), merge=True)

    @router.post("/leave")
    def leave(body: Invite):
        uid = actor.get()
        with store.tx() as db:
            room = active(db, body.key)
            if uid == room["host"]:
                raise ValueError("Use End group to close your own invitation.")
            removed = db.execute(
                "DELETE FROM picks WHERE invite=? AND uid=?", (room["invite"], uid)
            )
            if removed.rowcount:
                db.execute(
                    "UPDATE parties SET revision=revision+1 WHERE invite=?",
                    (room["invite"],),
                )
        return {"ok": True}

    @router.post("/end")
    def end():
        with store.tx() as db:
            db.execute("DELETE FROM parties WHERE host=?", (actor.get(),))
        return {"ok": True}

    return router
