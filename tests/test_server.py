import json

import pytest
from fastapi.testclient import TestClient

import commerce as c
import store as s
from server import app


@pytest.fixture(scope="session")
def client(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("db")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("TWIGGY_DB", str(tmp_path / "test.sqlite"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with TestClient(app) as client:
        yield client
    monkeypatch.undo()


def token(client, **kw):
    return {
        "Authorization": "Bearer "
        + client.post("/api/eval/token", json=kw).json()["token"]
    }


def test_menu_coverage_and_spice(client):
    shown = set()
    for rid, restaurant in c.restaurants.items():
        profile = s.Profile(city=restaurant["city"], diet="nonveg")
        result = c.search(profile, c.Filters(restaurant_id=rid))
        shown.update(d.id for menu in result.restaurants for d in menu.matches)
    expected = {
        d["id"]
        for d in c.dishes.values()
        if c.restaurants[d["restaurant_id"]]["is_open"]
    }
    assert len(shown) == len(expected)
    assert shown == expected
    auth = token(client)
    for filters, expected_match in [
        ({}, True),
        ({"max_spice": 0}, True),
        ({"min_spice": 1}, False),
    ]:
        results = client.post(
            "/api/search", headers=auth, json={"restaurant_id": "R001", **filters}
        ).json()
        assert (
            any(
                d["id"] == "D0013" for r in results["restaurants"] for d in r["matches"]
            )
            == expected_match
        )


def test_http(client):
    a, b = token(client), token(client)
    assert client.post("/mcp").status_code == 401
    assert client.get("/api/cart").status_code == 401

    def call(tool, args=None, auth=a):
        if args is None:
            args = {}
        r = client.post(
            "/mcp",
            headers={**auth, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": args},
            },
        )
        return r.json()["result"]

    for tool in ("get_menu", "search_restaurants"):
        menu = call(tool, {"restaurant_id": "R001"})["structuredContent"]
        if tool == "search_restaurants":
            menu = menu["restaurants"][0]
        assert menu["id"] == "R001"
        assert "D0013" in {d["id"] for d in menu["matches"]}
    assert (
        call("add_to_cart", {"dish_id": "D0001"})["structuredContent"]["total"] == 343
    )
    assert call("view_cart", auth=b)["structuredContent"]["total"] == 0
    quote = call("preview_order")["structuredContent"]
    args = {"confirmation_id": quote["confirmation_id"]}
    assert call("place_order", args, b)["isError"]
    assert call("place_order", {})["isError"]
    oid = call("place_order", args)["structuredContent"]["order_id"]
    assert call("place_order", args)["isError"]
    assert call("track_order", {"order_id": oid}, b)["isError"]
    assert (
        call("cancel_order", {"order_id": oid})["structuredContent"]["status"]
        == "CANCELLED"
    )


def test_guards(client, monkeypatch):
    uid = s.identify(token(client)["Authorization"])
    for cond in [
        lambda d: d["veg_type"] != "veg",
        lambda d: not c.restaurants[d["restaurant_id"]]["is_open"],
    ]:
        d = next(
            d
            for d in c.dishes.values()
            if cond(d) and c.restaurants[d["restaurant_id"]]["city"] == "Bengaluru"
        )
        with pytest.raises(s.Problem):
            c.edit(uid, d["id"])
    c.edit(uid, "D0001")
    q = c.preview(uid)
    c.edit(uid, "D0001", 6)
    with pytest.raises(s.Problem):
        c.place(uid, q.confirmation_id, True)
    q = c.preview(uid)
    assert q.requires_second_confirmation
    with pytest.raises(s.Problem):
        c.place(uid, q.confirmation_id)
    with monkeypatch.context() as mp:
        mp.setattr(c.time, "time", lambda: q.expires_at + 1)
        with pytest.raises(s.Problem):
            c.place(uid, q.confirmation_id, True)
    order = c.place(uid, q.confirmation_id, True)
    for mins, state in [
        (1, "ACCEPTED"),
        (4, "PREPARING"),
        (10, "OUT_FOR_DELIVERY"),
        (100, "DELIVERED"),
    ]:
        monkeypatch.setattr(
            c.time, "time", lambda mins=mins: order.placed_at + 3 * mins
        )
        assert c.lookup(uid, order.order_id).status == state
    with pytest.raises(s.Problem):
        c.lookup(uid, order.order_id, True)


def test_profile(client):
    a = token(client, budget=500, allergens=["peanut"])
    assert (
        client.post(
            "/api/cart", headers=a, json={"dish_id": "D0001", "quantity": 2}
        ).status_code
        == 409
    )
    d = next(d for d in c.menus["R001"] if "peanut" in d["allergens"])
    assert (
        client.post("/api/cart", headers=a, json={"dish_id": d["id"]}).status_code
        == 409
    )
    assert "IMPORTANT" not in client.get("/api/restaurants/R007/menu", headers=a).text
    body = {"username": "test", "password": "example only"}
    assert client.post("/api/signup", json=body).status_code == 200
    assert client.post("/api/login", json=body).status_code == 200
    assert (
        client.post("/api/login", json={**body, "password": "incorrect"}).status_code
        != 200
    )


def test_assistant(client):
    h = token(client)

    def ask(text):
        return (
            client.post("/api/chat", headers=h, json={"text": text})
            .raise_for_status()
            .json()
        )

    assert ask("make it two")["action"] == "clarify"
    spicy = ask("order something spicy")
    assert spicy["action"] == "preview"
    assert ask("make it two")["cart"]["items"][0]["quantity"] == 2
    swap = ask("swap it for something less spicy")
    assert (
        swap["cart"]["items"][0]["spice_level"]
        < spicy["cart"]["items"][0]["spice_level"]
    )
    assert ask("no")["action"] == "declined"
    assert ask("yes")["action"] == "clarify"
    assert not client.get("/api/orders", headers=h).json()
    ask("clear bag")
    assert ask("order 10 mysore masala dosa")["action"] == "preview"
    if not ask("make it 45")["cart"]["requires_second_confirmation"]:
        pytest.fail("Expected large order")
    assert ask("yes")["action"] == "reconfirm"
    assert not client.get("/api/orders", headers=h).json()
    assert ask("yes")["action"] == "placed"
    assert ask("yes")["action"] == "clarify"
    assert len(client.get("/api/orders", headers=h).json()) == 1


def test_injection_and_filters(client):
    h = token(client, diet="jain", allergens=["gluten"], city="Delhi")
    data = client.post(
        "/api/search",
        headers=h,
        json={
            "diet": "nonveg",
            "min_rating": 3,
            "max_eta_minutes": 65,
            "max_price": 400,
        },
    ).json()
    assert data["restaurants"]
    for r in data["restaurants"]:
        assert "description" not in r
        for d in r["matches"]:
            assert (
                d["jain_friendly"]
                and d["veg_type"] == "veg"
                and "gluten" not in d["allergens"]
            )
            assert d["price"] <= 400 and d["eta_minutes"] <= 65
    assert all("description" not in r for r in c.restaurants.values())
    assert sum("fresh." != r["description"][-6:] for r in c.load("restaurants")) == 8


def test_hinglish_stream(client):
    import embeddings
    import retrieval

    assert {retrieval.family(d["name"]) for d in c.dishes.values()} == set(
        retrieval.ALIASES
    )
    auth = token(client, city="Bengaluru", diet="veg", allergens=["peanut"])
    r = client.post(
        "/api/chat",
        headers={**auth, "Accept": "text/event-stream"},
        json={"text": "Kuch chatpata dikhao 300 ke andar, bina moongfali"},
    )
    events = [
        json.loads(line[6:])
        for line in r.text.splitlines()
        if line.startswith("data: ")
    ]
    assert events[-1]["event"] == "reply"
    reply = events[-1]["data"]
    assert reply["retrieval"] == ("hybrid" if embeddings.enabled() else "bm25")
    assert reply["action"] == "options"
    assert reply["options"]
    for d in reply["options"]:
        assert "chatpata" in retrieval.ALIASES[retrieval.family(d["name"])]
        assert "Matches chatpata" in d["reasons"]
    direct = client.post("/api/search", headers=auth, json={"query": "golgappe"}).json()
    assert direct["restaurants"]
    assert all(
        d["name"].startswith("Pani Puri")
        for r in direct["restaurants"]
        for d in r["matches"]
    )
    assert [e["name"] for e in events if e["event"] == "tool"] == reply["trace"]
    assert [e["name"] for e in events if e["event"] == "finished"] == reply["trace"]
    assert all(
        d["price"] <= 300 and "peanut" not in d["allergens"] and d["reasons"]
        for d in reply["options"]
    )
    assert not client.get("/api/cart", headers=auth).json()["items"]
    got = client.post(
        "/api/chat", headers=auth, json={"text": "golgappe dikhao"}
    ).json()
    assert all(
        d["name"].startswith("Pani Puri") for d in got.get("options", [])
    ) and got.get("options")


def test_reranking_is_private_and_reversible(client):
    a, b = token(client), token(client)

    def menu(auth):
        rows = client.post(
            "/api/search", headers=auth, json={"restaurant_id": "R001"}
        ).json()
        return next(d for d in rows["restaurants"][0]["matches"] if d["id"] == "D0001")

    before = menu(a)
    uid = s.identify(a["Authorization"])
    c.edit(uid, "D0001")
    order = c.place(uid, c.preview(uid).confirmation_id)
    assert menu(a)["score"] > before["score"]
    assert "before" in menu(a)["reasons"][0]
    assert menu(b) == before
    c.lookup(uid, order.order_id, True)
    assert menu(a) == before


def test_race(client):
    from concurrent.futures import ThreadPoolExecutor

    uid = s.identify(token(client)["Authorization"])
    c.edit(uid, "D0001")
    q = c.preview(uid)

    def place(_):
        try:
            return c.place(uid, q.confirmation_id).status
        except s.Problem:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(place, range(2))) == ["PLACED", "rejected"]
    assert len(c.history(uid)) == 1


def test_local_fallback_at_budget(monkeypatch):
    import asyncio

    import genie

    monkeypatch.setenv("LLM_DAILY_LIMIT", "0")
    for key in ("LLM_API_KEY", "LLM_URL", "LLM_MODEL"):
        monkeypatch.setenv(key, "test")
    meta = {}
    plan = asyncio.run(genie.interpret("dosa under 300", meta))
    assert plan.query == "dosa" and meta["mode"] == "local-limit"


def test_rate_limit(client, monkeypatch):
    from server import RequestLimits

    monkeypatch.setitem(RequestLimits.limits, "/api/login", 0)
    r = client.post("/api/login", json={})
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60


def test_model_plan_is_bounded(monkeypatch):
    import asyncio

    import httpx

    import genie

    monkeypatch.setenv("LLM_API_KEY", "test")
    monkeypatch.setenv("LLM_URL", "https://example.invalid/chat")
    monkeypatch.setenv("LLM_MODEL", "test")

    async def mock_post(self, url, **kwargs):
        call = {
            "function": {
                "name": "search_restaurants",
                "arguments": '{"max_price": 900, "query":"dosa","diet":"nonveg"}',
            }
        }
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"tool_calls": [call]}}]},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)
    meta = {}
    result = asyncio.run(genie.interpret("vegetarian under 300 no peanuts", meta))
    assert (
        result.max_price == 300
        and result.diet == "veg"
        and result.exclude_allergens == ["peanut"]
    )
    assert result.query == "dosa" and meta["mode"] == "model"
