"""Transactional state and policy shared by HTTP, MCP, and the chat client."""

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from pydantic import BaseModel, ConfigDict, Field

from catalogue import Profile, check, dishes, eta, restaurants

HASH = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
STEP = max(1, int(os.getenv("STEP_SECONDS", "12")))


@contextmanager
def tx(write=True):
    db = sqlite3.connect(os.getenv("DB_PATH", "twiggy.sqlite"), timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute("pragma foreign_keys=on")
        db.execute("begin immediate" if write else "begin")
        yield db
        db.commit()
    finally:
        db.close()


def setup():
    with tx() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(
          id INTEGER PRIMARY KEY, login TEXT UNIQUE, pw TEXT, profile TEXT NOT NULL,
          cart TEXT DEFAULT '{}', preview TEXT, expires REAL, extra INTEGER DEFAULT 0,
          chat_preview TEXT);
        CREATE TABLE IF NOT EXISTS cart_rules(
          uid INTEGER PRIMARY KEY REFERENCES users(id), rules TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(
          digest TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id), expires REAL);
        CREATE TABLE IF NOT EXISTS orders(
          id TEXT PRIMARY KEY, uid INTEGER REFERENCES users(id), snapshot TEXT,
          placed REAL, cancelled INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS parties(
          invite TEXT PRIMARY KEY, host INTEGER UNIQUE REFERENCES users(id),
          kitchen TEXT NOT NULL, expires REAL NOT NULL, revision INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS picks(
          invite TEXT REFERENCES parties(invite) ON DELETE CASCADE,
          uid INTEGER REFERENCES users(id), dish TEXT, qty INTEGER NOT NULL,
          PRIMARY KEY(invite,uid,dish));
        CREATE INDEX IF NOT EXISTS history ON orders(uid,placed);
        """)


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def session(db, uid):
    token = secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO sessions VALUES (?,?,?)", (digest(token), uid, time.time() + 86400)
    )
    return {"token": token}


def register(p, login=None, password=None):
    hashed = HASH.hash(password) if password else None
    with tx() as db:
        try:
            uid = db.execute(
                "INSERT INTO users(login,pw,profile) VALUES (?,?,?)",
                (login, hashed, p.model_dump_json()),
            ).lastrowid
        except sqlite3.IntegrityError:
            raise ValueError("Username unavailable") from None
        return session(db, uid)


def login(name, pw):
    with tx(False) as db:
        r = db.execute("SELECT * FROM users WHERE login=?", (name,)).fetchone()
    try:
        if not r or not HASH.verify(r["pw"], pw):
            raise ValueError("Invalid login")
    except VerifyMismatchError:
        raise ValueError("Invalid login") from None
    with tx() as db:
        return session(db, r["id"])


def identify(token):
    if not token:
        return None
    with tx(False) as db:
        r = db.execute(
            "SELECT uid FROM sessions WHERE digest=? AND expires>?",
            (digest(token), time.time()),
        ).fetchone()
        return r[0] if r else None


def user(db, uid):
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def profile(uid):
    with tx(False) as db:
        return Profile.model_validate_json(user(db, uid)["profile"])


def change(uid, p):
    with tx() as db:
        # A new allergy or diet invalidates outstanding contributions.
        db.execute(
            "UPDATE parties SET revision=revision+1 WHERE invite IN (SELECT invite FROM picks WHERE uid=?)",
            (uid,),
        )
        db.execute("DELETE FROM picks WHERE uid=?", (uid,))
        db.execute("DELETE FROM parties WHERE host=?", (uid,))
        db.execute("DELETE FROM cart_rules WHERE uid=?", (uid,))
        db.execute(
            "UPDATE users SET profile=?,cart='{}',preview=null,chat_preview=null WHERE id=?",
            (p.model_dump_json(), uid),
        )
    return p


class Filter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cuisine: str | None = None
    query: str = ""
    veg: bool = False
    max_price: int = Field(default=100000, ge=1)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_eta: int = Field(default=10000, ge=1)
    city: str | None = None
    min_spice: int = Field(default=1, ge=1, le=5)
    max_spice: int = Field(default=5, ge=1, le=5)
    exclude: list[str] = []
    jain: bool = False


class Item(BaseModel):
    dish_id: str
    name: str
    restaurant_id: str
    restaurant: str
    price: int
    eta_minutes: int
    allergens: list[str]
    spice_level: int
    veg_type: str
    jain_friendly: bool
    rating: float
    quantity: int = 1


class Kitchen(BaseModel):
    restaurant_id: str
    name: str
    cuisine: str
    city: str
    rating: float
    is_open: bool
    eta_minutes: int | None
    dishes: list[Item]


class Results(BaseModel):
    restaurants: list[Kitchen]


class Cart(BaseModel):
    items: list[Item]
    total: int
    budget: int
    eta_minutes: int
    needs_extra_confirmation: bool


class Preview(Cart):
    confirmation_id: str
    expires_at: float


class Order(Cart):
    order_id: str
    status: str
    placed_at: float


def item(p, d, n=1):
    return Item(
        **d,
        dish_id=d["id"],
        restaurant=restaurants[d["restaurant_id"]]["name"],
        eta_minutes=eta(p, d),
        quantity=n,
    )


def menu(p, r, f):
    items = []
    if r["city"] != p.city:
        raise ValueError("Outside your delivery city")
    for d in dishes.values():
        if d["restaurant_id"] != r["id"] or check(p, d):
            continue
        if f.veg and d["veg_type"] != "veg" or f.jain and not d["jain_friendly"]:
            continue
        if set(d["allergens"]) & set(f.exclude):
            continue
        if (
            d["price"] > min(p.budget, f.max_price)
            or not f.min_spice <= d["spice_level"] <= f.max_spice
        ):
            continue
        if (
            f.query.lower()
            not in (d["name"] + " " + r["name"] + " " + r["cuisine"]).lower()
        ):
            continue
        result = item(p, d)
        if result.eta_minutes <= f.max_eta:
            items.append(result)
    items.sort(key=lambda x: (-x.rating, x.eta_minutes, x.price))
    return Kitchen(
        **{k: r[k] for k in ["name", "cuisine", "city", "rating", "is_open"]},
        restaurant_id=r["id"],
        eta_minutes=min((x.eta_minutes for x in items), default=None),
        dishes=items,
    )


def search(p, f):
    found = []
    for r in restaurants.values():
        if r["city"] != p.city or not r["is_open"] or r["rating"] < f.min_rating:
            continue
        if f.city and f.city.casefold() != p.city.casefold():
            continue
        if f.cuisine and f.cuisine.lower() not in r["cuisine"].lower():
            continue
        k = menu(p, r, f)
        if k.dishes:
            found.append(k)
    return Results(restaurants=sorted(found, key=lambda x: (-x.rating, x.eta_minutes)))


class CartRules(BaseModel):
    """Temporary limits can only tighten a cart. Clear it to start a fresh request."""

    model_config = ConfigDict(extra="forbid")
    budget: int = Field(100000, ge=1, le=100000)
    exclude: list[str] = Field(default_factory=list)
    veg: bool = False
    jain: bool = False
    max_eta: int = Field(10000, ge=1)

    def combined(self, other):
        return CartRules(
            budget=min(self.budget, other.budget),
            max_eta=min(self.max_eta, other.max_eta),
            exclude=sorted(set(self.exclude + other.exclude)),
            veg=self.veg or other.veg,
            jain=self.jain or other.jain,
        )


def constraints(db, uid):
    r = db.execute("SELECT rules FROM cart_rules WHERE uid=?", (uid,)).fetchone()
    return CartRules.model_validate_json(r[0]) if r else CartRules()


def chat_rules(uid):
    with tx(False) as db:
        return constraints(db, uid)


def snapshot(p, cart, rules=None):
    rules = rules or CartRules()
    p = p.model_copy(update={"budget": min(p.budget, rules.budget)})
    items = []
    for key, n in cart.items():
        if key not in dishes:
            raise ValueError("Unknown dish")
        d = dishes[key]
        err = check(p, d)
        if err:
            raise ValueError(err)
        if not 1 <= n <= 100:
            raise ValueError("Choose 1 to 100 portions")
        line = item(p, d, n)
        if (
            (rules.veg or rules.jain)
            and line.veg_type != "veg"
            or rules.jain
            and not line.jain_friendly
        ):
            raise ValueError("This cart conflicts with the requested diet.")
        if set(line.allergens).intersection(rules.exclude):
            raise ValueError(
                "This cart conflicts with the requested allergen exclusions."
            )
        if line.eta_minutes > rules.max_eta:
            raise ValueError("This order would arrive later than requested.")
        items.append(line)
    if len({x.restaurant_id for x in items}) > 1:
        raise ValueError("One kitchen per cart. Clear or swap first.")
    total = sum(i.quantity * i.price for i in items)
    if total > p.budget:
        raise ValueError(
            f"₹{total} exceeds your ₹{p.budget} budget. Review your budget first."
        )
    return Cart(
        items=items,
        total=total,
        budget=p.budget,
        eta_minutes=max((x.eta_minutes for x in items), default=0),
        needs_extra_confirmation=total > 2000,
    )


def update(uid, dish_id="", quantity=1, mode="add", replace_id=None, limits=None):
    with tx() as db:
        u = user(db, uid)
        cart = json.loads(u["cart"])
        if mode == "clear":
            cart = {}
        elif mode != "view":
            if mode == "swap":
                if replace_id not in cart:
                    raise ValueError("Choose an existing item to swap")
                del cart[replace_id]
            if mode == "set" and quantity == 0:
                cart.pop(dish_id, None)
            elif quantity <= 0:
                raise ValueError("Quantity must be positive")
            else:
                cart[dish_id] = quantity + (
                    cart.get(dish_id, 0) if mode in ("add", "swap") else 0
                )
        rules = constraints(db, uid)
        if limits:
            rules = rules.combined(limits)
        if not cart:
            rules = CartRules()
        result = snapshot(Profile.model_validate_json(u["profile"]), cart, rules)
        if mode != "view":
            save_cart(db, uid, cart, rules)
        return result


def save_cart(db, uid, cart, rules):
    # Private cart edits, including a group merge, retire any outstanding invitation.
    db.execute("DELETE FROM parties WHERE host=?", (uid,))
    if cart:
        db.execute(
            "INSERT OR REPLACE INTO cart_rules VALUES (?,?)",
            (uid, rules.model_dump_json()),
        )
    else:
        db.execute("DELETE FROM cart_rules WHERE uid=?", (uid,))
    db.execute(
        "UPDATE users SET cart=?,preview=null,chat_preview=null,extra=0 WHERE id=?",
        (json.dumps(cart), uid),
    )


def preview(uid):
    with tx() as db:
        u = user(db, uid)
        result = snapshot(
            Profile.model_validate_json(u["profile"]),
            json.loads(u["cart"]),
            constraints(db, uid),
        )
        if not result.items:
            raise ValueError("Your cart is empty")
        cid = secrets.token_urlsafe(24)
        expires = time.time() + 180
        db.execute(
            "UPDATE users SET preview=?,expires=?,extra=0,chat_preview=null WHERE id=?",
            (cid, expires, uid),
        )
        return Preview(**result.model_dump(), confirmation_id=cid, expires_at=expires)


def place(uid, cid, confirmed_again=False):
    with tx() as db:
        u = user(db, uid)
        if not cid or u["preview"] != cid or time.time() >= u["expires"]:
            raise ValueError("Confirmation invalid or expired. Preview again.")
        result = snapshot(
            Profile.model_validate_json(u["profile"]),
            json.loads(u["cart"]),
            constraints(db, uid),
        )
        if not result.items:
            raise ValueError("Empty cart")
        if result.needs_extra_confirmation and not (
            u["extra"] and confirmed_again is True
        ):
            db.execute("UPDATE users SET extra=1 WHERE id=?", (uid,))
        else:
            db.execute("DELETE FROM cart_rules WHERE uid=?", (uid,))
            db.execute("DELETE FROM parties WHERE host=?", (uid,))
            oid = secrets.token_hex(8)
            now = time.time()
            db.execute(
                "INSERT INTO orders(id,uid,snapshot,placed) VALUES(?,?,?,?)",
                (oid, uid, result.model_dump_json(), now),
            )
            db.execute(
                "UPDATE users SET cart='{}',preview=null,chat_preview=null,extra=0 WHERE id=?",
                (uid,),
            )
            return Order(
                **result.model_dump(), order_id=oid, status="PLACED", placed_at=now
            )
    raise ValueError("Above ₹2,000. Ask again, then retry with confirmed_again=true.")


def track(uid, oid=None, cancel=False):
    with tx(cancel) as db:
        r = (
            db.execute(
                "SELECT * FROM orders WHERE uid=? AND id=?", (uid, oid)
            ).fetchone()
            if oid
            else db.execute(
                "SELECT * FROM orders WHERE uid=? ORDER BY placed DESC LIMIT 1", (uid,)
            ).fetchone()
        )
        if not r:
            raise ValueError("Order not found")
        status = (
            "CANCELLED"
            if r["cancelled"]
            else STAGES[min(4, max(0, int((time.time() - r["placed"]) // STEP)))]
        )
        if cancel:
            if status not in STAGES[:2]:
                raise ValueError("Cancellation window closed")
            db.execute(
                "UPDATE orders SET cancelled=1 WHERE id=? AND uid=?", (r["id"], uid)
            )
            status = "CANCELLED"
        return Order(
            **json.loads(r["snapshot"]),
            order_id=r["id"],
            status=status,
            placed_at=r["placed"],
        )


def chat_preview(uid, cid=None):
    with tx() as db:
        r = user(db, uid)
        if cid is not None:
            if cid and r["preview"] != cid:
                raise ValueError("Cart changed. Preview again.")
            if not cid and r["chat_preview"] and r["preview"] == r["chat_preview"]:
                db.execute("UPDATE users SET preview=null,extra=0 WHERE id=?", (uid,))
            db.execute("UPDATE users SET chat_preview=? WHERE id=?", (cid, uid))
        return r["chat_preview"], bool(r["extra"])
