"""An independent MCP client over a real socket. Creates and cancels a simulated order."""

import asyncio
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main(base):
    async with httpx.AsyncClient(timeout=15) as http:
        response = await http.post(
            base + "/api/eval/token",
            json={
                "city": "Bengaluru",
                "diet": "veg",
                "allergens": ["peanut"],
                "budget": 500,
            },
        )
        http.headers["Authorization"] = (
            "Bearer " + response.raise_for_status().json()["token"]
        )
        async with (
            streamable_http_client(base + "/mcp", http_client=http) as (r, w, _),
            ClientSession(r, w) as session,
        ):
            await session.initialize()
            tools = (await session.list_tools()).tools
            assert all(tool.inputSchema and tool.outputSchema for tool in tools)
            print("Discovered", len(tools), "typed tools")

            async def call(name, **args):
                result = await session.call_tool(name, args)
                if result.isError:
                    raise ValueError(result.content[0].text)
                print(name, "OK")
                return result.structuredContent

            await call("search_restaurants", cuisine="South Indian", max_price=500)
            await call("get_menu", restaurant_id="R001")
            await call("add_to_cart", dish_id="D0001", quantity=1)
            assert (await call("view_cart"))["total"] == 343
            preview = await call("preview_order")
            assert preview["total"] == 343 and preview["items"][0]["id"] == "D0001"
            order = await call(
                "place_order", confirmation_id=preview["confirmation_id"]
            )
            await call("track_order", order_id=order["order_id"])
            assert (await call("cancel_order", order_id=order["order_id"]))[
                "status"
            ] == "CANCELLED"


if __name__ == "__main__":
    asyncio.run(
        main(sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8878")
    )
