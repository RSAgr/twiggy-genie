"""An independent MCP client over a real socket. Creates and cancels a simulated order."""

import asyncio
import json
import re
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main(base, frontend=None):
    async with httpx.AsyncClient(timeout=15) as http:
        if frontend:
            headers = {"Origin": frontend}
            health = await http.get(base + "/health", headers=headers, timeout=100)
            assert health.raise_for_status().json()["ok"]
            assert health.headers["access-control-allow-origin"] == frontend
            preflight = {
                **headers,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,content-type",
            }
            url = base + "/api/chat"
            check = await http.options(url, headers=preflight)
            assert (
                check.raise_for_status().headers["access-control-allow-origin"]
                == frontend
            )
            preflight["Origin"] = "https://untrusted.invalid"
            blocked = await http.options(url, headers=preflight)
            assert "access-control-allow-origin" not in blocked.headers
            print("Static site origin allowed and other origins blocked")
        # Free hosts may be starting the process on this first, read-only request.
        site = frontend or base
        home = (await http.get(site + "/", timeout=100)).raise_for_status()
        assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', home.text)
        assert len(assets) >= 2, "Missing React bundle"
        for path in assets:
            asset = (await http.get(site + path)).raise_for_status()
            assert "text/html" not in asset.headers["content-type"] and asset.content
            if frontend and path.endswith(".js"):
                assert base in asset.text, "Missing API origin in static build"
        print("React index and assets OK")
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

        async def chat(text):
            response = await http.post(base + "/api/chat", json={"text": text})
            return response.raise_for_status().json()

        question = await chat("Do you have dosa?")
        assert question["action"] == "options" and question["options"]
        assert all(
            d["quantity"] == 1 and "dosa" in d["name"].lower()
            for d in question["options"]
        )
        assert not (await http.get(base + "/api/cart")).json()["items"]
        print("Availability question kept the bag empty", question["mode"])
        places = await chat("Browse menus")
        menu = await chat("Menu " + places["restaurants"][0]["id"])
        preview = await chat("option 1")
        assert preview["cart"]["items"][0]["id"] == menu["options"][0]["id"]
        placed = await chat("yes")
        order_id = placed["order"]["order_id"]
        assert (await chat("status"))["order"]["order_id"] == order_id
        assert not (await http.get(base + "/api/cart")).json()["items"]
        print("Menu, cart, confirmed order and status OK")
        stream = (
            await http.post(
                base + "/api/chat",
                json={"text": "Kuch chatpata dikhao 300 ke andar"},
                headers={"Accept": "text/event-stream"},
            )
        ).raise_for_status()
        frames = [
            json.loads(line[6:])
            for line in stream.text.splitlines()
            if line.startswith("data: ")
        ]
        final = frames[-1]["data"]
        assert final["action"] == "options" and final["options"]
        assert all(
            "peanut" not in dish["allergens"] and dish["price"] <= 300
            for dish in final["options"]
        )
        assert [e["name"] for e in frames if e["event"] == "finished"] == final["trace"]
        print(
            "Hinglish chat stream OK",
            final["mode"],
            final["retrieval"],
            [d["name"] for d in final["options"]],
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
            suggestions = await call(
                "search_restaurants", preference="crispy breakfast", max_price=300
            )
            assert suggestions["restaurants"]
            assert all(
                dish["veg_type"] == "veg"
                and "peanut" not in dish["allergens"]
                and dish["price"] <= 300
                for r in suggestions["restaurants"]
                for dish in r["matches"]
            )
            print("Constrained MCP recommendations OK", suggestions["retrieval"])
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
        main(
            sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8878",
            sys.argv[2].rstrip("/") if len(sys.argv) > 2 else None,
        )
    )
