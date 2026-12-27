import asyncio
import json
import os
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field, StrictBool

import parties
import store as s
from catalogue import Profile, restaurants

actor = ContextVar("actor")
hosts = ["localhost:*", "127.0.0.1:*", "testserver"]
for name in ("PUBLIC_HOST", "RENDER_EXTERNAL_HOSTNAME"):
    if os.getenv(name):
        hosts.append(os.environ[name])
mcp = FastMCP(
    "Twiggy Genie",
    stateless_http=True,
    json_response=True,
    log_level="ERROR",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[
            proto + "://" + h for h in hosts for proto in ["http", "https"]
        ],
    ),
)


@mcp.tool()
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    query: str = "",
    veg: bool = False,
    max_price: int = 100000,
    min_rating: float = 0,
    max_eta: int = 10000,
    min_spice: int = 1,
    max_spice: int = 5,
    exclude: list[str] | None = None,
    jain: bool = False,
) -> s.Results:
    """Find open kitchens and matching dishes in your delivery city. ETA in minutes. Prices in INR."""
    params = locals().copy()
    params["exclude"] = exclude or []
    return s.search(s.profile(actor.get()), s.Filter(**params))


@mcp.tool()
def get_menu(restaurant_id: str) -> s.Kitchen:
    """Get one menu filtered by profile, allergens and default budget."""
    if restaurant_id not in restaurants:
        raise ValueError("Unknown restaurant")
    return s.menu(s.profile(actor.get()), restaurants[restaurant_id], s.Filter())


class Edit(BaseModel):
    dish_id: str = ""
    quantity: int = Field(1, ge=0, le=100, strict=True)
    mode: Literal["add", "set", "swap", "clear"] = "add"
    replace_id: str | None = None


@mcp.tool()
def add_to_cart(
    dish_id: str = "",
    quantity: Annotated[int, Field(ge=0, le=100)] = 1,
    mode: Literal["add", "set", "swap", "clear"] = "add",
    replace_id: str | None = None,
    limits: s.CartRules | None = None,
) -> s.Cart:
    """Add portions. Set quantity zero in set mode to remove. Swap replaces replace_id atomically."""
    return s.update(actor.get(), dish_id, quantity, mode, replace_id, limits)


@mcp.tool()
def view_cart() -> s.Cart:
    """Read your current cart, total, budget and ETA."""
    return s.update(actor.get(), mode="view")


@mcp.tool()
def preview_order() -> s.Preview:
    """Issue a three-minute single-use confirmation. Show this preview and wait for explicit approval."""
    return s.preview(actor.get())


@mcp.tool()
def place_order(confirmation_id: str, confirmed_again: StrictBool = False) -> s.Order:
    """Only after approval. Above INR 2000 ask twice and pass confirmed_again on the retry."""
    return s.place(actor.get(), confirmation_id, confirmed_again)


@mcp.tool()
def track_order(order_id: str | None = None) -> s.Order:
    """Get your order's simulated status. Defaults to your latest order."""
    return s.track(actor.get(), order_id)


@mcp.tool()
def cancel_order(order_id: str) -> s.Order:
    """Cancel your order before preparation begins."""
    return s.track(actor.get(), order_id, True)


wire = mcp.streamable_http_app()


@asynccontextmanager
async def lifespan(app):
    s.setup()
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)


class Authorize:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        req = Request(scope)
        path = scope["path"]
        if path not in [
            "/api/signup",
            "/api/login",
            "/api/eval/token",
            "/api/health",
        ] and (path.startswith(("/api/", "/mcp"))):
            auth = req.headers.get("authorization", "")
            uid = s.identify(auth[7:]) if auth.lower().startswith("bearer ") else None
            if not uid:
                return await JSONResponse(
                    {"detail": "Bearer token required"},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
            mark = actor.set(uid)
            try:
                return await self.app(scope, receive, send)
            finally:
                actor.reset(mark)
        return await self.app(scope, receive, send)


app.add_middleware(Authorize)
app.include_router(parties.routes(actor))
app.router.routes.extend(wire.routes)


@app.exception_handler(ValueError)
async def invalid(req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{3,60}$")
    password: str = Field(min_length=10, max_length=128)


class Signup(Credentials):
    profile: Profile


@app.post("/api/eval/token")
def token(p: Profile):
    return s.register(p)


@app.post("/api/signup")
def signup(body: Signup):
    return s.register(body.profile, body.username.lower(), body.password)


@app.post("/api/login")
def login(body: Credentials):
    return s.login(body.username.lower(), body.password)


@app.post("/api/logout")
def logout(request: Request):
    with s.tx() as db:
        db.execute(
            "DELETE FROM sessions WHERE digest=?",
            (s.digest(request.headers["authorization"][7:]),),
        )
    return {"ok": True}


@app.get("/api/profile")
def me():
    return s.profile(actor.get())


@app.put("/api/profile")
def change(p: Profile):
    return s.change(actor.get(), p)


@app.get("/api/restaurants")
def find(q: Annotated[s.Filter, Query()]):
    return s.search(me(), q)


@app.get("/api/restaurants/{restaurant_id}/menu")
def kitchen(restaurant_id: str):
    return get_menu(restaurant_id)


@app.post("/api/cart")
def edit(x: Edit):
    return add_to_cart(**x.model_dump())


app.get("/api/cart")(view_cart)
app.post("/api/orders/preview")(preview_order)


class Approval(BaseModel):
    confirmation_id: str
    confirmed_again: StrictBool = False


@app.post("/api/orders")
def submit(x: Approval):
    return place_order(**x.model_dump())


@app.get("/api/orders/{order_id}")
def order(order_id: str):
    return track_order(order_id)


app.post("/api/orders/{order_id}/cancel")(cancel_order)


@app.get("/api/orders/{order_id}/events")
async def events(order_id: str):
    uid = actor.get()
    s.track(uid, order_id)

    async def progress():
        last = None
        while True:
            current = s.track(uid, order_id).status
            if current != last:
                yield "data: " + json.dumps({"status": current}) + "\n\n"
                last = current
            if current in ["CANCELLED", "DELIVERED"]:
                break
            await asyncio.sleep(1)

    return StreamingResponse(
        progress(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
def health():
    return {"ok": True, "restaurants": len(restaurants), "dishes": len(s.dishes)}


@app.get("/")
def index():
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"), name="static")


class Message(BaseModel):
    message: str = Field(min_length=1, max_length=500)


@app.post("/api/chat")
async def chat(body: Message):
    from mcp.server.fastmcp.exceptions import ToolError

    import genie

    who = actor.get()

    async def stream():
        queue = asyncio.Queue()

        async def call(name, **args):
            await queue.put(
                {
                    "tool": name,
                    "arguments": {
                        k: v for k, v in args.items() if k != "confirmation_id"
                    },
                }
            )
            await asyncio.sleep(0)
            _, result = await mcp.call_tool(name, args)
            if name == "place_order":
                await queue.put({"tracking": result["order_id"]})
            return result

        async def answer():
            try:
                kind, text = await genie.run(who, body.message, call)
            except (ToolError, ValueError) as exc:
                kind, text = "blocked", str(exc).split(": ", 1)[-1]
            except Exception:  # noqa: BLE001  # End the SSE stream without exposing internals.
                kind, text = (
                    "error",
                    "I could not complete that request. Please review your cart.",
                )
            for word in text.split(" "):
                await queue.put({"delta": word + " "})
                await asyncio.sleep(0.004)
            await queue.put({"outcome": kind})

        task = asyncio.create_task(answer())
        try:
            while True:
                event = await queue.get()
                yield "data: " + json.dumps(event) + "\n\n"
                if "outcome" in event:
                    break
        finally:
            task.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
