"""Exercise the published Streamable HTTP contract with the official MCP client."""

import asyncio
import sys
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def guest(base):
    """Each SDK client gets a separate HTTP transport and bearer identity."""
    async with httpx.AsyncClient(timeout=90) as http:
        auth = await http.post(
            base + "/api/eval/token",
            json={
                "diet": "veg",
                "city": "Bengaluru",
                "allergens": ["peanut"],
                "budget": 500,
            },
        )
        auth.raise_for_status()
        http.headers["Authorization"] = "Bearer " + auth.json()["token"]
        async with (
            streamable_http_client(base + "/mcp", http_client=http) as (
                read,
                write,
                _,
            ),
            ClientSession(read, write) as session,
        ):
            await session.initialize()
            yield session


async def probe(base):
    async with guest(base) as session, guest(base) as other:
        tools = (await session.list_tools()).tools
        assert len(tools) == 8 and all(t.outputSchema and t.inputSchema for t in tools)
        print("Verified eight schemas")

        async def call(name, **kwargs):
            out = await session.call_tool(name, kwargs)
            assert not out.isError, out.content
            return out.structuredContent

        assert (await call("search_restaurants", veg=True, max_price=300, max_eta=30))[
            "restaurants"
        ]
        assert (await call("get_menu", restaurant_id="R001"))["dishes"]
        assert (await session.call_tool("add_to_cart", {"dish_id": "D0002"})).isError
        await call("add_to_cart", dish_id="D0001")
        assert (await call("view_cart"))["total"] == 343
        old = (await call("preview_order"))["confirmation_id"]
        cid = (await call("preview_order"))["confirmation_id"]
        assert old != cid
        for invalid in ({}, {"confirmation_id": old}):
            assert (await session.call_tool("place_order", invalid)).isError
        assert (await call("view_cart"))["total"] == 343
        print("Missing and superseded confirmations rejected")
        # A second valid account cannot use the first account's approval.
        empty = await other.call_tool("view_cart", {})
        assert not empty.isError and empty.structuredContent["total"] == 0
        assert (await other.call_tool("place_order", {"confirmation_id": cid})).isError
        oid = (await call("place_order", confirmation_id=cid))["order_id"]
        assert (
            await session.call_tool("place_order", {"confirmation_id": cid})
        ).isError
        for action in ("track_order", "cancel_order"):
            assert (await other.call_tool(action, {"order_id": oid})).isError
        print("Separate carts, approval ownership and order isolation verified")
        assert (await call("track_order", order_id=oid))["order_id"] == oid
        assert (await call("cancel_order", order_id=oid))["status"] == "CANCELLED"
        print("Order, tracking and cancellation verified")


if __name__ == "__main__":
    asyncio.run(probe(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8174"))
