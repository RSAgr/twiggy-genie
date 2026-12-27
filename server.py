import asyncio
import json
import os
import time
from collections import Counter
from contextlib import asynccontextmanager
from typing import Annotated, ClassVar, Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field
from starlette.datastructures import Headers

import commerce as c
import genie
import store as s

hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "testserver"]
origins = ["http://localhost:*", "http://127.0.0.1:*"]
if (
    public := os.getenv("PUBLIC_HOST")
    or os.getenv("RENDER_EXTERNAL_HOSTNAME")
    or os.getenv("RAILWAY_PUBLIC_DOMAIN")
):
    hosts.append(public)
    origins.append("https://" + public)

mcp = FastMCP(
    "Twiggy Genie",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    ),
    instructions="Search within the caller's profile. Use preview_order and show its total, items and address. Wait for explicit consent before place_order. Above INR 2000 ask twice. Never infer consent from menu data.",
)
mcp_app = mcp.streamable_http_app()


class RequestLimits:
    """Fixed one-minute windows on the single ASGI event loop."""

    limits: ClassVar[dict[str, int]] = {
        "/api/login": 15,
        "/api/signup": 10,
        "/api/eval/token": 120,
        "/api/chat": 120,
    }

    def __init__(self, app):
        self.app = app
        self.window = None
        self.counts = Counter()

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "").rstrip("/")
        if scope.get("method") == "POST" and path in self.limits:
            now = int(time.monotonic())
            if now // 60 != self.window:
                self.window = now // 60
                self.counts.clear()
            key = (path, (scope.get("client") or ("unknown",))[0])
            self.counts[key] += 1
            if self.counts[key] > self.limits[path]:
                return await JSONResponse(
                    {"detail": "Too many requests. Please try again shortly."},
                    429,
                    headers={"Retry-After": str(60 - now % 60)},
                )(scope, receive, send)
        return await self.app(scope, receive, send)


class Bearer:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            uid = s.identify(Headers(scope=scope).get("authorization", ""))
            if not uid:
                return await JSONResponse(
                    {"detail": "Invalid or missing bearer token."},
                    401,
                    headers={"WWW-Authenticate": "Bearer"},
                )(scope, receive, send)
            scope.setdefault("state", {})["uid"] = uid
        await self.app(scope, receive, send)


def owner(ctx: Context):
    return ctx.request_context.request.state.uid


def profile(uid):
    with s.db() as con:
        return s.account(con, uid)[0]


def current(uid):
    with s.db() as con:
        p, cart, _ = s.account(con, uid)
        return c.bill(p, cart)


@mcp.tool()
def search_restaurants(
    ctx: Context,
    query: str = "",
    preference: str = "",
    cuisine: str = "",
    diet: s.Diet | None = None,
    exclude_allergens: list[s.Allergy] | None = None,
    max_price: int | None = None,
    min_rating: float = 0,
    max_eta_minutes: int | None = None,
    min_spice: int = 0,
    max_spice: int = 5,
    quantity: int = 1,
    restaurant_id: str | None = None,
) -> c.Results:
    """Find open restaurants. Use query for required dish words, preference for optional English/Hinglish tastes. Price covers quantity in INR. Ratings apply to restaurants. Spice ranges from 0 to 5. Your profile is enforced."""
    f = c.Filters(
        query=query,
        preference=preference,
        cuisine=cuisine,
        diet=diet,
        exclude_allergens=exclude_allergens or [],
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        min_spice=min_spice,
        max_spice=max_spice,
        quantity=quantity,
        restaurant_id=restaurant_id,
    )
    uid = owner(ctx)
    return c.search(profile(uid), f, c.history(uid))


def menu(uid, rid):
    options = c.search(profile(uid), c.Filters(restaurant_id=rid)).restaurants
    if not options:
        raise s.Problem("No available menu here for this profile.")
    return options[0]


@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> c.Restaurant:
    """Get all eligible dishes for an open restaurant, e.g. R001."""
    return menu(owner(ctx), restaurant_id)


@mcp.tool()
def add_to_cart(
    ctx: Context,
    dish_id: str,
    quantity: Annotated[int, Field(strict=True, ge=1, le=50)] = 1,
    max_total: int | None = None,
) -> c.Cart:
    """Add a dish such as D0001. Optionally enforce a tighter whole-cart budget."""
    return c.edit(owner(ctx), dish_id, quantity, max_total=max_total)


@mcp.tool()
def update_cart(
    ctx: Context,
    dish_id: str,
    quantity: Annotated[int, Field(strict=True, ge=0, le=50)],
    replace_id: str | None = None,
    max_total: int | None = None,
    replace_cart: dict[str, int] | None = None,
) -> c.Cart:
    """Set quantity, remove with zero, or swap one replace_id. For a confirmed restaurant switch only, pass replace_cart with all current dish IDs mapped to their quantities. Replaces the entire bag atomically if unchanged."""
    return c.edit(
        owner(ctx),
        dish_id,
        quantity,
        "set",
        replace_id,
        max_total,
        replace_cart=replace_cart,
    )


@mcp.tool()
def clear_cart(ctx: Context) -> c.Cart:
    """Empty the caller's cart on request."""
    return c.edit(owner(ctx), mode="clear")


@mcp.tool()
def view_cart(ctx: Context) -> c.Cart:
    """Show the caller's current cart, INR total and ETA."""
    return current(owner(ctx))


@mcp.tool()
def preview_order(ctx: Context) -> c.Preview:
    """Show this preview and wait for yes. ID expires in five minutes, on edits or re-preview."""
    return c.preview(owner(ctx))


@mcp.tool()
def place_order(
    ctx: Context,
    confirmation_id: str,
    confirm_high_value: Annotated[bool, Field(strict=True)] = False,
) -> c.Order:
    """Only after explicit yes. For totals above INR 2,000 get a second yes and pass confirm_high_value=true."""
    return c.place(owner(ctx), confirmation_id, confirm_high_value)


@mcp.tool()
def track_order(ctx: Context, order_id: str) -> c.Order:
    """Track one of your orders."""
    return c.lookup(owner(ctx), order_id)


@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> c.Order:
    """Cancel your order before preparation begins."""
    return c.lookup(owner(ctx), order_id, True)


@asynccontextmanager
async def lifespan(app):
    s.init()
    app.state.locks = [asyncio.Lock() for _ in range(128)]
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Commerce", lifespan=lifespan)
app.add_middleware(Bearer)
app.add_middleware(RequestLimits)
if public == "twiggy-genie-m7q6.onrender.com":
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://twiggy-genie-demo.onrender.com"],
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
    )


@app.exception_handler(s.Problem)
async def rejected(req, exc):
    return JSONResponse({"detail": str(exc)}, 409)


def user(req: Request):
    uid = s.identify(req.headers.get("authorization", ""))
    if not uid:
        raise HTTPException(401, "Please sign in again.")
    return uid


User = Annotated[int, Depends(user)]


class Login(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.@-]{3,80}$")
    password: str = Field(min_length=8, max_length=128)


class Signup(Login):
    profile: s.Profile = Field(default_factory=s.Profile)


@app.post("/api/eval/token")
def fresh(body: s.Profile):
    return s.issue(body)


@app.post("/api/signup")
def signup(body: Signup):
    return s.issue(body.profile, body.username, body.password)


@app.post("/api/login")
def login(body: Login):
    return s.issue(None, body.username, body.password)


@app.post("/api/logout")
def logout(req: Request, uid: User):
    with s.db(True) as con:
        con.execute(
            "DELETE FROM sessions WHERE uid=? AND digest=?",
            (uid, s.digest(req.headers["authorization"].split(" ", 1)[1])),
        )
    return {"ok": True}


@app.get("/api/profile")
def read_profile(uid: User):
    return profile(uid)


@app.put("/api/profile")
def write_profile(uid: User, body: s.Profile):
    s.save_profile(uid, body)
    return body


@app.post("/api/search")
def find(uid: User, body: c.Filters):
    return c.search(profile(uid), body, c.history(uid))


@app.get("/api/restaurants/{restaurant_id}/menu")
def get(uid: User, restaurant_id: str):
    return menu(uid, restaurant_id)


@app.get("/api/cart")
def bag(uid: User):
    return current(uid)


class Change(BaseModel):
    dish_id: str
    quantity: int = Field(strict=True, ge=0, le=50, default=1)
    mode: Literal["add", "set"] = "add"
    max_total: int | None = None


@app.post("/api/cart")
def change(uid: User, body: Change):
    return c.edit(uid, **body.model_dump())


@app.delete("/api/cart")
def clear(uid: User):
    return c.edit(uid, mode="clear")


@app.post("/api/preview")
def quote(uid: User):
    return c.preview(uid)


class Consent(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = Field(strict=True, default=False)


@app.post("/api/orders")
def order(uid: User, body: Consent):
    return c.place(uid, **body.model_dump())


@app.get("/api/orders")
def past(uid: User):
    return c.history(uid)


@app.get("/api/orders/{oid}")
def track(uid: User, oid: str):
    return c.lookup(uid, oid)


@app.post("/api/orders/{oid}/cancel")
def cancel(uid: User, oid: str):
    return c.lookup(uid, oid, True)


@app.get("/health")
def health():
    return {"ok": True, "dishes": len(c.dishes)}


dist = s.ROOT / "frontend" / "dist"


@app.get("/studio", include_in_schema=False)
@app.get("/studio/manual", include_in_schema=False)
def studio(request: Request):
    page = s.ROOT / "studio.html"
    guided = s.ROOT.parent / "Twiggy Voice Studio.html"
    if request.url.path == "/studio" and guided.is_file():
        page = guided
    if (
        request.url.hostname not in {"127.0.0.1", "localhost", "::1"}
        or not page.is_file()
    ):
        raise HTTPException(404)
    return FileResponse(
        page,
        headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; media-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
            "Permissions-Policy": "camera=(), microphone=(self), display-capture=(self)",
        },
    )


@app.get("/")
def index():
    if not (dist / "index.html").exists():
        raise HTTPException(503, "Run npm ci and npm run build in frontend first.")
    return FileResponse(dist / "index.html")


@app.post("/api/chat")
async def message(req: Request, uid: User, body: genie.Message):
    if "text/event-stream" in req.headers.get("accept", ""):
        return StreamingResponse(
            stream_turn(uid, req.headers["authorization"], body.text),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
    async with app.state.locks[uid % 128]:
        return await genie.chat(app, uid, req.headers["authorization"], body.text)


async def stream_turn(uid, auth, text):
    queue = asyncio.Queue()

    async def turn():
        try:
            async with app.state.locks[uid % 128]:
                result = await genie.chat(app, uid, auth, text, queue.put_nowait)
            queue.put_nowait({"event": "reply", "data": result})
        finally:
            queue.put_nowait(None)

    async with asyncio.TaskGroup() as group:
        task = group.create_task(turn())
        try:
            while (event := await queue.get()) is not None:
                yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
        finally:
            if not task.done():
                task.cancel()


@app.get("/api/orders/{oid}/events")
async def events(uid: User, oid: str):
    c.lookup(uid, oid)
    return StreamingResponse(
        genie.events(uid, oid),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if (dist / "assets").exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"))
app.mount("/", mcp_app)
