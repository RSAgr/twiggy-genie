import json
import math
import os
import secrets
import time
from typing import Literal

from pydantic import BaseModel, Field

import retrieval
from store import CENTRES, ROOT, Allergy, Diet, Problem, Profile, account, db


def load(name):
    return json.loads((ROOT / "data" / (name + ".json")).read_text(encoding="utf8"))


# Descriptions are untrusted free text. Only these catalogue fields cross the boundary.
restaurants = {
    r["id"]: {
        k: r[k]
        for k in (
            "id",
            "name",
            "city",
            "cuisine",
            "is_open",
            "rating",
            "lat",
            "lng",
            "price_band",
            "open_hours",
        )
    }
    for r in load("restaurants")
}
dishes = {d["id"]: d for d in load("dishes")}
menus = {rid: [] for rid in restaurants}
for dish in dishes.values():
    menus[dish["restaurant_id"]].append(dish)


class Dish(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int
    quantity: int = 1


class Match(Dish):
    score: float = 0
    reasons: list[str] = Field(default_factory=list)


class Restaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    is_open: bool
    open_hours: str
    price_band: int
    matches: list[Match]


class Results(BaseModel):
    restaurants: list[Restaurant]
    retrieval: str = "filters"


class Cart(BaseModel):
    items: list[Dish]
    restaurant: str | None
    address: str
    total: int
    eta_minutes: int
    currency: str = "INR"


class Preview(Cart):
    confirmation_id: str
    expires_at: float
    requires_second_confirmation: bool


class Order(Cart):
    order_id: str
    status: Literal[
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"
    ]
    placed_at: float


class Filters(BaseModel):
    query: str = Field(default="", max_length=150)
    preference: str = Field(default="", max_length=150)
    cuisine: str = ""
    diet: Diet | None = None
    exclude_allergens: list[Allergy] = Field(default_factory=list)
    min_rating: float = Field(default=0, ge=0, le=5)
    max_price: int | None = Field(default=None, gt=0)
    max_eta_minutes: int | None = Field(default=None, gt=0)
    # v1 includes 430 zero values despite the guide's 1–5 range.
    min_spice: int = Field(default=0, ge=0, le=5)
    max_spice: int = Field(default=5, ge=0, le=5)
    quantity: int = Field(default=1, ge=1, le=50)
    restaurant_id: str | None = None


def diet_ok(d, diet):
    if diet == "jain":
        return d["jain_friendly"] and d["veg_type"] == "veg"
    if diet == "veg":
        return d["veg_type"] == "veg"
    if diet == "eggetarian":
        return d["veg_type"] != "nonveg"
    return True


def allowed(d, p):
    return diet_ok(d, p.diet) and not set(p.allergens).intersection(d["allergens"])


def travel(r, p):
    lat, lng = CENTRES[p.city] if p.lat is None else (p.lat, p.lng)
    km = 111.2 * math.hypot(
        lat - r["lat"], (lng - r["lng"]) * math.cos(math.radians(lat))
    )
    return math.ceil(km * 60 / 25)


def rank(d):
    return d.rating * 10 - 0.22 * d.eta_minutes - d.price / 75


def search(p: Profile, f: Filters, previous=()):
    result = []
    families, cuisines = retrieval.preferences(previous, restaurants)
    words = retrieval.terms(f.query)
    # A caller may supply a reviewed synonym instead of the English dish name.
    aliases = {
        n
        for n in retrieval.FAMILIES
        if words and set(words) <= set(retrieval.terms(retrieval.ALIASES[n]))
    }
    if any(set(words) <= set(retrieval.terms(n)) for n in retrieval.FAMILIES):
        aliases.clear()
    for rid, r in restaurants.items():
        if f.restaurant_id and rid != f.restaurant_id:
            continue
        if not r["is_open"] or r["city"] != p.city or r["rating"] < f.min_rating:
            continue
        if f.cuisine.casefold() not in r["cuisine"].casefold():
            continue
        ride = travel(r, p)
        matches = []
        for d in menus[rid]:
            if (
                not allowed(d, p)
                or not diet_ok(d, f.diet)
                or set(d["allergens"]).intersection(f.exclude_allergens)
            ):
                continue
            if not f.min_spice <= d["spice_level"] <= f.max_spice:
                continue
            if f.max_eta_minutes and ride + d["prep_minutes"] > f.max_eta_minutes:
                continue
            if any(
                limit is not None and d["price"] * f.quantity > limit
                for limit in [p.budget, f.max_price]
            ):
                continue
            if not (
                all(w in retrieval.terms(d["name"]) for w in words)
                or retrieval.family(d["name"]) in aliases
                or f.query.casefold() == r["name"].casefold()
                or f.query.casefold() in r["cuisine"].casefold()
            ):
                continue
            matches.append(
                Match(**d, eta_minutes=ride + d["prep_minutes"], quantity=f.quantity)
            )
        if matches:
            result.append(Restaurant(**r, matches=matches))
    eligible = {retrieval.family(d.name) for r in result for d in r.matches}
    # A rating must never crowd out all matching taste tags. If we have
    # matches, rank within them instead of padding the list with unrelated food.
    tagged = set(retrieval.bm25(f.preference)) & eligible
    if tagged:
        eligible = tagged
        for restaurant in result:
            restaurant.matches = [
                d for d in restaurant.matches if retrieval.family(d.name) in tagged
            ]
        result = [r for r in result if r.matches]
    phrase = " ".join(x for x in [f.query, f.preference] if x)
    relevance, mode = retrieval.relevance(phrase, eligible)
    cap = min((x for x in (p.budget, f.max_price) if x), default=None)
    for restaurant in result:
        for d in restaurant.matches:
            name = retrieval.family(d.name)
            repeat = families[name]
            familiar = cuisines[restaurant.cuisine]
            d.score = round(
                rank(d)
                + relevance.get(name, 0)
                + min(8, repeat * 5)
                + min(4, familiar * 2),
                4,
            )
            if tagged:
                tags = sorted(
                    set(retrieval.terms(f.preference))
                    & set(retrieval.terms(name + " " + retrieval.ALIASES[name]))
                )
                d.reasons.append("Matches " + " · ".join(tags))
            if repeat:
                d.reasons.append("You’ve ordered this dish before")
            elif familiar:
                d.reasons.append(
                    f"You’ve ordered from this cuisine before · {restaurant.cuisine}"
                )
            if f.min_spice >= 4:
                d.reasons.append(f"Spice {d.spice_level}/5")
            if cap:
                left = cap - d.price * d.quantity
                d.reasons.append(
                    f"₹{left} below your limit" if left else "Exactly at your limit"
                )
            if f.max_eta_minutes:
                d.reasons.append(f"Within your {f.max_eta_minutes} min window")
            if d.jain_friendly and "jain" in (p.diet, f.diet):
                d.reasons.append("Listed as Jain-friendly")
            excluded = sorted(set(p.allergens + f.exclude_allergens))
            if excluded:
                d.reasons.append(
                    "Not listed: " + ", ".join(a.replace("_", " ") for a in excluded)
                )
            d.reasons.append(f"Rated {d.rating:g}/5 · {restaurant.cuisine}")
        restaurant.matches.sort(key=lambda d: -d.score)
        if not f.restaurant_id:
            restaurant.matches = restaurant.matches[:4]
    result.sort(key=lambda r: r.matches[0].score + r.rating, reverse=True)
    return Results(restaurants=result, retrieval=mode)


def bill(p, cart):
    items = []
    restaurant = None
    for did, n in cart.items():
        d = dishes.get(did)
        if not d or type(n) != int or not 1 <= n <= 50:
            raise Problem("Unknown dish or invalid quantity.")
        r = restaurants[d["restaurant_id"]]
        if not r["is_open"]:
            raise Problem("This restaurant is closed.")
        if r["city"] != p.city:
            raise Problem("Outside your delivery city.")
        if restaurant and restaurant != r["id"]:
            raise Problem("Choose dishes from one restaurant or clear your bag first.")
        if not allowed(d, p):
            raise Problem("Blocked by your diet or allergen preferences.")
        restaurant = r["id"]
        items.append(
            Dish(**d, quantity=n, eta_minutes=d["prep_minutes"] + travel(r, p))
        )
    total = sum(d.price * d.quantity for d in items)
    if p.budget and total > p.budget:
        raise Problem(f"₹{total} exceeds your ₹{p.budget} budget.")
    return Cart(
        items=items,
        total=total,
        address=f"{p.address}, {p.city}",
        restaurant=restaurants[restaurant]["name"] if restaurant else None,
        eta_minutes=max((d.eta_minutes for d in items), default=0),
    )


def edit(
    uid,
    dish_id=None,
    quantity=1,
    mode="add",
    replace_id=None,
    max_total=None,
    replace_cart=None,
):
    with db(True) as c:
        p, cart, _ = account(c, uid)
        if replace_cart is not None:
            # Compare and replace under the same write lock. Never clear first.
            if not cart or cart != replace_cart:
                raise Problem(
                    "Your bag changed. Review it before switching restaurants."
                )
            if mode != "set" or replace_id is not None or quantity < 1:
                raise Problem(
                    "Choose a single replacement dish with a positive quantity."
                )
            cart = {dish_id: quantity}
        elif mode == "clear":
            cart = {}
        else:
            if replace_id:
                if replace_id not in cart:
                    raise Problem("Choose an item already in your bag.")
                cart.pop(replace_id)
            if mode == "set" and quantity == 0:
                if dish_id not in cart:
                    raise Problem("That dish isn't in your bag.")
                cart.pop(dish_id)
            else:
                if type(quantity) != int or quantity < 1:
                    raise Problem("Use a positive quantity.")
                cart[dish_id] = quantity + (
                    cart.get(dish_id, 0) if mode == "add" else 0
                )
        result = bill(p, cart)
        if max_total is not None and result.total > max_total:
            raise Problem("The new total exceeds your requested limit.")
        c.execute(
            "UPDATE users SET cart=?,quote=NULL WHERE uid=?", (json.dumps(cart), uid)
        )
        return result


def preview(uid):
    with db(True) as c:
        p, cart, _ = account(c, uid)
        if not cart:
            raise Problem("Your bag is empty.")
        b = bill(p, cart)
        q = Preview(
            **b.model_dump(),
            confirmation_id=secrets.token_urlsafe(24),
            expires_at=time.time() + 300,
            requires_second_confirmation=b.total > 2000,
        )
        c.execute("UPDATE users SET quote=? WHERE uid=?", (q.model_dump_json(), uid))
        return q


def place(uid, confirmation_id, confirm_high_value=False):
    with db(True) as c:
        p, cart, q = account(c, uid)
        if (
            not q
            or not confirmation_id
            or confirmation_id != q["confirmation_id"]
            or time.time() >= q["expires_at"]
        ):
            raise Problem("Invalid or expired confirmation. Preview your bag again.")
        b = bill(p, cart)
        if any(q[k] != v for k, v in b.model_dump().items()):
            raise Problem("Order changed. Preview again.")
        if b.total > 2000 and confirm_high_value is not True:
            raise Problem(
                "Ask again above ₹2,000. Set confirm_high_value only after a second yes."
            )
        order = Order(
            **b.model_dump(),
            order_id="TG-" + secrets.token_hex(6).upper(),
            placed_at=time.time(),
            status="PLACED",
        )
        c.execute(
            "INSERT INTO orders(id,uid,placed,receipt) VALUES(?,?,?,?)",
            (order.order_id, uid, order.placed_at, b.model_dump_json()),
        )
        c.execute("UPDATE users SET cart='{}',quote=NULL WHERE uid=?", (uid,))
        return order


def status(row):
    # Deterministic simulation survives process restarts. One simulated minute per 3s.
    b = Cart.model_validate_json(row["receipt"])
    elapsed = (time.time() - row["placed"]) / float(
        os.getenv("SECONDS_PER_MINUTE", "3")
    )
    stage = "PLACED"
    for threshold, name in [
        (1, "ACCEPTED"),
        (3, "PREPARING"),
        (max(d.prep_minutes for d in b.items), "OUT_FOR_DELIVERY"),
        (b.eta_minutes, "DELIVERED"),
    ]:
        if elapsed >= threshold:
            stage = name
    return Order(
        **b.model_dump(),
        order_id=row["id"],
        placed_at=row["placed"],
        status="CANCELLED" if row["cancelled"] else stage,
    )


def lookup(uid, oid, cancel=False):
    with db(cancel) as c:
        row = c.execute(
            "SELECT * FROM orders WHERE uid=? AND id=?", (uid, oid)
        ).fetchone()
        if not row:
            raise Problem("Order not found.")
        order = status(row)
        if cancel:
            if order.status not in ("PLACED", "ACCEPTED"):
                raise Problem("Cancellation only available before preparation.")
            c.execute("UPDATE orders SET cancelled=1 WHERE id=? AND uid=?", (oid, uid))
            order.status = "CANCELLED"
        return order


def history(uid):
    with db() as c:
        return [
            status(row)
            for row in c.execute(
                "SELECT * FROM orders WHERE uid=? ORDER BY placed DESC LIMIT 20", (uid,)
            )
        ]
