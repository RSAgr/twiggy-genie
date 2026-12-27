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
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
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
    # With peanut exclusion and a price cap only one chatpata family remains.
    # No semantic reordering is possible, so the model stays cold.
    assert {retrieval.family(d["name"]) for d in reply["options"]} == {"Pani Puri"}
    assert reply["retrieval"] == "bm25"
    multi = client.post(
        "/api/search", headers=token(client), json={"preference": "chatpata"}
    ).json()
    assert (
        len(
            {
                retrieval.family(d["name"])
                for r in multi["restaurants"]
                for d in r["matches"]
            }
        )
        > 1
    )
    assert multi["retrieval"] == ("hybrid" if embeddings.enabled() else "bm25")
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


def test_studio_is_local_only(client):
    assert client.get("/studio").status_code == 404
    page = client.get("/studio", headers={"host": "127.0.0.1:8890"})
    assert page.status_code == 200
    assert "Record voice" in page.text or "Start recording" in page.text
    manual = client.get("/studio/manual", headers={"host": "127.0.0.1:8890"})
    assert "Start recording" in manual.text
    assert client.get("/studio/manual").status_code == 404
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert "GROQ_API_KEY" not in page.text


def test_model_plan_is_bounded(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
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


def test_browse_to_status_without_model(client, monkeypatch):
    import genie

    async def unexpected(*args):
        pytest.fail("Menu and checkout must never call a model")

    monkeypatch.setattr(genie, "interpret", unexpected)
    headers = token(client, city="Bengaluru", diet="veg", allergens=["peanut"])

    def ask(text):
        result = (
            client.post("/api/chat", headers=headers, json={"text": text})
            .raise_for_status()
            .json()
        )
        assert result["steps"] == ["commands"]
        return result

    rid = ask("Browse menus")["restaurants"][0]["id"]
    menu = ask("Menu " + rid)
    assert "get_menu" in menu["trace"]
    assert all(
        d["veg_type"] == "veg" and "peanut" not in d["allergens"]
        for d in menu["options"]
    )
    assert ask("yes")["action"] == "clarify"
    quote = ask("option 1")
    assert quote["action"] == "preview"
    assert quote["cart"]["items"][0]["id"] == menu["options"][0]["id"]
    assert client.get("/api/orders", headers=headers).json() == []
    order = ask("yes")["order"]
    assert order["total"] == quote["cart"]["total"]
    assert ask("status")["order"]["order_id"] == order["order_id"]
    assert ask("yes")["action"] == "clarify"
    assert not client.get("/api/cart", headers=headers).json()["items"]


def test_read_only_questions_and_hinglish_quantity(client):
    headers = token(client)

    def ask(text):
        return (
            client.post("/api/chat", headers=headers, json={"text": text})
            .raise_for_status()
            .json()
        )

    for prompt in (
        "Do you have dosa?",
        "How much is a masala dosa?",
        "What can I get under 300?",
    ):
        result = ask(prompt)
        assert result["action"] == "options" and result["options"]
        assert all(d["quantity"] == 1 for d in result["options"])
        assert not {"add_to_cart", "update_cart", "place_order"}.intersection(
            result["trace"]
        )
    assert ask("yes")["action"] == "clarify"
    assert not client.get("/api/cart", headers=headers).json()["items"]
    quote = ask("do masala dosas")
    dish = quote["cart"]["items"][0]
    assert dish["quantity"] == 2 and "masala dosa" in dish["name"].lower()
    assert ask("show me something less spicy")["action"] in ("options", "refused")
    assert client.get("/api/cart", headers=headers).json()["items"] == [dish]


def test_profile_budget_covers_existing_bag_in_menu_and_search(client):
    headers = token(client, budget=180)

    def ask(text):
        return (
            client.post("/api/chat", headers=headers, json={"text": text})
            .raise_for_status()
            .json()
        )

    options = ask("menu R109")["options"]
    n = next(i for i, d in enumerate(options, 1) if d["price"] == 92)
    assert ask(f"option {n}")["cart"]["total"] == 92
    assert len(ask("browse menus")["restaurants"]) > 1
    for text in ("menu", "menu R109", "show me pani puri"):
        result = ask(text)
        assert all(d["price"] * d["quantity"] <= 88 for d in result.get("options", []))
        assert client.get("/api/cart", headers=headers).json()["total"] == 92


def test_restaurant_switch(client):
    headers = token(client, diet="veg", allergens=["peanut"], budget=500)

    def ask(text):
        result = (
            client.post("/api/chat", headers=headers, json={"text": text})
            .raise_for_status()
            .json()
        )
        assert result["steps"] == ["commands"]
        return result

    def cart():
        return client.get("/api/cart", headers=headers).json()

    places = ask("Browse menus")["restaurants"]
    first, second = [r["id"] for r in places[:2]]
    ask("menu " + first)
    ask("option 1")
    assert not ask("menu")["switching"]
    ask("option 2")
    original = cart()
    assert len(original["items"]) == 2
    choices = ask("Browse menus")["restaurants"]
    assert {r["id"] for r in choices} == {r["id"] for r in places}
    assert [r["id"] for r in choices if r["current"]] == [first]
    assert ask("yes")["action"] == "clarify"

    def request_switch():
        other = ask("menu " + second)
        assert other["switching"]
        assert all(
            d["veg_type"] == "veg" and "peanut" not in d["allergens"]
            for d in other["options"]
        )
        prompt = ask("option 1")
        assert prompt["action"] == "switch" and prompt["trace"] == ["view_cart"]
        assert cart() == original
        return other["options"][0]

    request_switch()
    assert ask("Keep my bag")["action"] == "declined"
    assert ask("switch restaurant")["action"] == "clarify"
    assert cart() == original
    selected = request_switch()
    preview = ask("switch restaurant")
    assert preview["action"] == "preview"
    assert preview["trace"] == ["update_cart", "preview_order"]
    assert [d["id"] for d in cart()["items"]] == [selected["id"]]
    assert client.get("/api/orders", headers=headers).json() == []
    assert ask("yes")["action"] == "placed"


def test_switch_rechecks_bag_and_replacement_budget(client):
    headers = token(client, budget=180)

    def ask(text):
        return (
            client.post("/api/chat", headers=headers, json={"text": text})
            .raise_for_status()
            .json()
        )

    options = ask("menu R109")["options"]
    n = next(i for i, d in enumerate(options, 1) if d["price"] == 92)
    ask(f"option {n}")
    other = next(
        r
        for r in ask("restaurants")["restaurants"]
        if r["id"] != "R109"
        and any(
            88 < d["price"] <= 180 for d in c.menus[r["id"]] if d["veg_type"] == "veg"
        )
    )
    new = ask("menu " + other["id"])["options"]
    selected = next(i for i, d in enumerate(new, 1) if 88 < d["price"] <= 180)
    assert ask(f"option {selected}")["action"] == "switch"
    client.delete("/api/cart", headers=headers).raise_for_status()
    assert ask("yes")["action"] == "refused"
    assert client.get("/api/cart", headers=headers).json()["items"] == []
    assert client.get("/api/orders", headers=headers).json() == []


def test_failed_switch_is_atomic(client):
    headers = token(client, budget=500)
    previous = (
        client.post("/api/cart", headers=headers, json={"dish_id": "D0001"})
        .raise_for_status()
        .json()
    )
    result = (
        client.post(
            "/mcp",
            headers={**headers, "Accept": "application/json, text/event-stream"},
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "update_cart",
                    "arguments": {
                        "dish_id": "D0001",
                        "quantity": 2,
                        "replace_cart": {"D0001": 1},
                    },
                },
            },
        )
        .raise_for_status()
        .json()["result"]
    )
    assert result["isError"]
    assert client.get("/api/cart", headers=headers).json() == previous


def test_inference_failure_keeps_lexical_results(monkeypatch):
    import embeddings
    import retrieval

    class BrokenEncoder:
        def encode(self, texts):
            raise RuntimeError("Unavailable")

    monkeypatch.setattr(embeddings, "enabled", lambda: True)
    monkeypatch.setattr(retrieval, "index", lambda: (BrokenEncoder(), None))
    scores, mode = retrieval.relevance(
        "crispy breakfast fallback", {"Masala Dosa", "Dal Makhani"}
    )
    assert mode == "bm25" and scores["Masala Dosa"] > 0


@pytest.mark.parametrize("scenario", ["success", "invalid", "rate_limit"])
def test_groq_planning_via_sdk(client, monkeypatch, scenario):
    import httpx
    from groq import AsyncGroq

    import genie

    calls = []

    def dispatch(request):
        calls.append(request)
        if scenario == "rate_limit":
            return httpx.Response(429, json={"error": {"message": "test"}})
        name = "search_restaurants" if scenario == "success" else "place_order"
        selection = {
            "type": "function",
            "id": "1",
            "function": {
                "name": name,
                "arguments": json.dumps({"query": "dosa", "max_price": 900}),
            },
        }
        return httpx.Response(
            200,
            json={
                "id": "mock",
                "created": 1,
                "object": "chat.completion",
                "model": "mock",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "tool_calls",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [selection],
                        },
                    }
                ],
                "usage": {"total_tokens": 42},
            },
        )

    def sdk(**kwargs):
        return AsyncGroq(
            **kwargs,
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(dispatch)),
        )

    monkeypatch.setattr(genie, "AsyncGroq", sdk)
    monkeypatch.setenv("GROQ_API_KEY", "mock")
    monkeypatch.setenv("LLM_DAILY_LIMIT", "10")
    monkeypatch.setattr(genie, "_model_calls", 0)
    headers = token(client, city="Bengaluru")
    reply = client.post(
        "/api/chat",
        headers=headers,
        json={"text": "show me vegetarian options under 300"},
    ).json()
    assert reply["steps"] == ["commands", "plan", "search"]
    assert (
        len(calls) == 1
        and str(calls[0].url) == "https://api.groq.com/openai/v1/chat/completions"
    )
    payload = json.loads(calls[0].content)
    assert [t["function"]["name"] for t in payload["tools"]] == ["search_restaurants"]
    assert "City centre" not in str(payload)
    assert reply["mode"] == ("groq" if scenario == "success" else "fallback")
    assert reply["action"] == "options" and all(
        d["price"] <= 300 for d in reply["options"]
    )
    if scenario == "success":
        assert reply["usage"]["total_tokens"] == 42
        assert all("dosa" in d["name"].lower() for d in reply["options"])
    assert client.get("/api/orders", headers=headers).json() == []
