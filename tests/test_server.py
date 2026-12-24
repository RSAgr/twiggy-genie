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

    assert (
        call("get_menu", {"restaurant_id": "R001"})["structuredContent"]["id"] == "R001"
    )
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
