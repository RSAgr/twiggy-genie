"""A bounded planner. Only the consent state machine can invoke place_order."""

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict, get_args

import httpx
from groq import AsyncGroq, GroqError
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, Field, ValidationError

import commerce as c
import retrieval
import store as s


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def number(text, pattern):
    m = re.search(pattern, text)
    if not m:
        return None
    return {"one": 1, "two": 2, "three": 3, "four": 4, "do": 2, "ek": 1, "teen": 3}.get(
        m[1], int(m[1]) if m[1].isdigit() else None
    )


def browsing(text):
    """Classify price, availability and recommendation questions before any cart edit."""
    return bool(
        re.search(
            r"\b(show|list|find|search|suggest|recommend|options|browse|dikhao|batao|bata|btao|available|availability|price|prices|cost|menu|दिखाओ|बताओ)\b"
            r"|\b(?:what|which|how much|do you|do we|do they|can i see|can i browse|kya hai|kitne ka)\b",
            text,
        )
    )


def parse(text):
    t = (
        text.replace("non-veg", "nonveg")
        .replace("non veg", "nonveg")
        .replace("biryanis", "biryani")
        .replace("bangalore", "bengaluru")
    )
    for pattern, name in (
        (r"\b(dosa|idli|paratha|biryani|roll|salad|brownie|thali)s\b", r"\1"),
        (r"\b(?:gol ?gapp[ae]s?|ph?uchka|gupchup|panipuri)\b", "pani puri"),
        (r"\bbiriyani\b", "biryani"),
        (r"\bidly\b", "idli"),
        (r"\bdosai\b", "dosa"),
        (r"\b(?:moongfali|mungfali|groundnuts?)\b", "peanut"),
        (r"\banda\b", "egg"),
        (r"\bdoodh\b", "dairy"),
        (r"\bjhinga\b", "prawn"),
    ):
        t = re.sub(pattern, name, t)
    t = re.sub(
        r"\b(peanuts?|dairy|egg|soy|gluten|shellfish|tree nuts?)\s+(?:nahi|nahin|mat)\b",
        r"without \1",
        t,
    )
    t = re.sub(r"(\d+)\s*(?:ke andar|se kam|tak)", r"under \1", t)
    cap = number(
        t,
        r"(?:under|below|within|budget(?: of)?|max(?:imum)?|up to|less than)\s*(?:rs\.?|₹)?\s*(\d+)(?!\d|\s*min)",
    )
    eta = number(t, r"(\d+)\s*min")
    qty = number(
        re.sub(r"\bdo (?=you\b|we\b|they\b|i\b)", "", t),
        r"(?:^|order |get |get me |add |for |you have |show me |make (?:it|that) |send |want )(one|two|three|four|ek|do|teen|\d+)\b(?!\s*min)",
    )
    f = c.Filters(
        max_price=cap, max_eta_minutes=eta, quantity=qty if qty is not None else 1
    )
    if re.search(r"\bjain\b", t):
        f.diet = "jain"
    elif re.search(r"\bveg(?:etarian)?\b", t):
        f.diet = "veg"
    elif "eggetarian" in t:
        f.diet = "eggetarian"
    if re.search(r"less spicy|mild|not spicy|kam teekha|teekha nahi", t):
        f.max_spice = 2
    elif re.search(r"spicy|teekha|teekhi|tikha", t):
        f.min_spice = 4
    for a in get_args(s.Allergy):
        term = a.replace("_", "[ _-]")
        if re.search(
            r"(?:no |without |allergic to |avoid |exclude |free of |bina )[^,.]{0,44}\b"
            + term
            + r"s?\b|\b"
            + term
            + r"s?[- ]free",
            t,
        ):
            f.exclude_allergens.append(a)
    if re.search(r"\b(no nuts|nut[- ]free|without nuts)\b", t):
        f.exclude_allergens += ["peanut", "tree_nut"]
    if (
        re.search(r"\b(?:allerg\w*|without|avoid|free of|no|bina)\b", t)
        and not f.exclude_allergens
    ):
        raise s.Problem(
            "I couldn't verify that exclusion. Which supported allergen should I filter out?"
        )
    named = re.search(r"\bfrom (.+?)(?:,|$)", t)
    if named:
        f.query = named[1]
        return f
    base = t.split(" for something ")[-1] if "swap" in t else t
    for cuisine in sorted(
        {r["cuisine"].lower() for r in c.restaurants.values()}, key=len, reverse=True
    ):
        if cuisine == "biryani":
            continue
        if cuisine.rstrip("s") in base:
            f.cuisine = cuisine
            base = base.replace(cuisine.rstrip("s"), "")
            break
    if re.search(r"\bsweet\b|meetha|mitha\b|mithai", base):
        f.cuisine = "Desserts"
    if "light" in base:
        f.cuisine = "Healthy"
    food_words = {
        w.lower() for d in c.dishes.values() for w in d["name"].split(" (")[0].split()
    } - {"veg"}
    tokens = re.findall("[a-z]+", base)
    f.query = " ".join(
        w for w in tokens if w in food_words and w not in f.exclude_allergens
    )
    unknown = re.search(
        r"\b(pizza|burger|sushi|tacos?|pasta|momos?|sandwich|ice cream|coffee|tea|vegan)\b",
        base,
    )
    if unknown:
        f.query = unknown[0]
    # Only forward topical food words to the local model. Never embed venue text.
    soft = [
        w
        for w in tokens
        if w in retrieval.DF
        and w not in food_words
        and w not in f.exclude_allergens
        and w not in {"veg", "egg", "chicken", "paneer"}
    ]
    if soft:
        f.preference = " ".join(soft)[:150]
    return f


_model_day = -1
_model_calls = 0


def reserve_model_call():
    """Single event loop. Count attempts, including errors, before yielding to HTTP."""
    global _model_day, _model_calls
    day = int(time.time() // 86400)
    if day != _model_day:
        _model_day, _model_calls = day, 0
    limit = os.getenv("LLM_DAILY_LIMIT", "75")
    if not limit.isdecimal() or _model_calls >= int(limit):
        return False
    _model_calls += 1
    return True


async def interpret(text, meta):
    """Optional tool-calling model for richer phrasing. No IDs, tools with side effects, or profile data sent."""
    local = parse(text)
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    key = os.getenv("LLM_API_KEY")
    url = os.getenv("LLM_URL")
    model = (
        (os.getenv("GROQ_MODEL") or "openai/gpt-oss-20b")
        if groq_key
        else os.getenv("LLM_MODEL")
    )
    if not groq_key and not (key and model and url):
        return local
    if not reserve_model_call():
        meta["mode"] = "local-limit"
        return local
    payload = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": "Translate this food request to search filters. Query is just dish keywords, no adjectives, quantity or city. Use empty query for general searches. Cuisines: Healthy, Biryani, Desserts, Chinese, North Indian, South Indian, Seafood, Street Food. Do not invent constraints. For vague messages leave filters empty.",
            },
            {"role": "user", "content": text},
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "search_restaurants",
                    "description": "Find matching dishes",
                    "parameters": c.Filters.model_json_schema(),
                },
            }
        ],
        "tool_choice": {"type": "function", "function": {"name": "search_restaurants"}},
    }
    try:
        if groq_key:
            async with AsyncGroq(
                api_key=groq_key,
                base_url="https://api.groq.com",
                max_retries=0,
                timeout=8,
            ) as client:
                reply = await client.chat.completions.create(
                    **payload, max_completion_tokens=1024
                )
                data = reply.model_dump()
        else:
            async with httpx.AsyncClient(timeout=8) as client:
                reply = await client.post(
                    url, headers={"Authorization": "Bearer " + key}, json=payload
                )
                data = reply.raise_for_status().json()
        meta.update(
            mode="groq" if groq_key else "model",
            model=model,
            usage=data.get("usage") or {},
        )
        [selection] = data["choices"][0]["message"]["tool_calls"]
        call = selection["function"]
        if call["name"] != "search_restaurants":
            raise ValueError()
        plan = c.Filters.model_validate_json(call["arguments"])
        # Explicit local constraints take priority over inferred fields.
        merged = {**plan.model_dump(), **local.model_dump(exclude_defaults=True)}
        merged["exclude_allergens"] = sorted(
            set(plan.exclude_allergens + local.exclude_allergens)
        )
        return c.Filters.model_validate(merged)
    except (GroqError, httpx.HTTPError, KeyError, TypeError, ValueError, IndexError):
        meta["mode"] = "fallback"
        return local


def summary(q):
    lines = ", ".join(f"{d['quantity']} × {d['name']}" for d in q["items"])
    return f"{lines} from {q['restaurant']} · ₹{q['total']} total · {q['eta_minutes']} min to {q['address']}."


@dataclass
class Context:
    uid: int
    text: str
    state: dict
    tool: Callable
    meta: dict
    budget: int | None


class Turn(TypedDict, total=False):
    bag: dict
    filters: c.Filters
    choice: dict
    replace: str | None
    limit: int | None
    reply: dict


def answer(action, message, **extra):
    return {"reply": {"action": action, "message": message, **extra}}


async def review(ctx, reasons=None):
    tool, state = ctx.tool, ctx.state
    state.pop("options", None)
    q = await tool("preview_order")
    state.update(
        quote=q["confirmation_id"],
        high=q["requires_second_confirmation"],
        again=False,
    )
    return answer(
        "preview",
        summary(q) + " Place this order? Say yes to confirm.",
        reasons=reasons or [],
        cart={k: v for k, v in q.items() if k != "confirmation_id"},
    )


async def commands(turn: Turn, runtime: Runtime[Context]):
    ctx = runtime.context
    uid, t, state, tool = ctx.uid, ctx.text, ctx.state, ctx.tool
    pending = state.pop("switch", None)
    yes = t in ("yes", "yes please", "confirm", "haan", "ha")
    if t in ("switch restaurant", "confirm switch", "yes switch") or (pending and yes):
        if not pending or pending["expires"] <= time.time():
            return answer(
                "clarify", "Choose a dish again before switching restaurants."
            )
        dish = pending["dish"]
        await tool(
            "update_cart",
            dish_id=dish["id"],
            quantity=dish["quantity"],
            replace_cart=pending["items"],
            max_total=state.get("limit"),
        )
        # Switching is only a cart edit. Checkout needs fresh, separate consent.
        return await review(ctx, dish.get("reasons"))
    if pending and t in ("keep my bag", "no", "nope", "nah", "nahi", "stop", "cancel"):
        return answer(
            "declined", "Your original bag is unchanged. You can keep browsing."
        )
    if yes or t in ("place order", "place it"):
        if not state.get("quote"):
            return answer(
                "clarify",
                "I need a current preview first. Would you like to review your bag?",
            )
        if state["high"] and not state["again"]:
            state["again"] = True
            return answer(
                "reconfirm",
                "This order exceeds ₹2,000. Please say yes again to approve the higher amount.",
            )
        q = state.pop("quote")
        order = await tool(
            "place_order", confirmation_id=q, confirm_high_value=state["again"]
        )
        state.clear()
        return answer(
            "placed",
            f"Order {order['order_id']} placed. I'll follow its progress here.",
            order=order,
        )
    state.pop("quote", None)
    if t in ("no", "nope", "nah", "nahi", "stop"):
        return answer("declined", "Nothing placed. Your bag is saved for edits.")
    if t in ("clear", "clear cart", "clear bag", "empty bag"):
        state.clear()
        return answer("cleared", "Your bag is empty.", cart=await tool("clear_cart"))
    if t.startswith(("track", "cancel order", "cancel my order", "status")):
        orders = c.history(uid)
        if not orders:
            return answer(
                "clarify", "There are no orders yet. What would you like to try?"
            )
        oid = re.search(r"tg-[a-f0-9]+", t)
        order = await tool(
            "cancel_order" if t.startswith("cancel") else "track_order",
            order_id=oid[0].upper() if oid else orders[0].order_id,
        )
        return answer(
            "status",
            f"{order['order_id']} · {order['status'].replace('_', ' ').lower()}",
            order=order,
        )
    bag = await tool("view_cart")
    items = bag["items"]
    if t in (
        "preview",
        "review",
        "review bag",
        "checkout",
        "show cart",
        "view cart",
        "review my bag",
    ):
        return await review(ctx)
    if t in ("my usual", "the usual", "reorder", "usual"):
        past = [o for o in c.history(uid) if o.status != "CANCELLED"]
        if not past:
            return answer(
                "clarify",
                "I haven't seen a previous order yet. Which dish would you like?",
            )
        if items or len(past[0].items) != 1:
            return answer(
                "clarify",
                "Quick reorder needs an empty bag and a single previous dish. What should I add?",
            )
        d = past[0].items[0]
        await tool("add_to_cart", dish_id=d.id, quantity=d.quantity)
        return await review(ctx)
    direct = re.fullmatch(r"set (d\d{4}) to (\d{1,2})", t)
    if direct:
        did = direct[1].upper()
        if not any(d["id"] == did for d in items):
            raise s.Problem("That dish is no longer in your bag.")
        updated = await tool(
            "update_cart",
            dish_id=did,
            quantity=int(direct[2]),
            max_total=state.get("limit"),
        )
        if not updated["items"]:
            state.clear()
            return answer("cleared", "Your bag is empty.")
        return await review(ctx)
    change = re.fullmatch(
        r"(?:make (?:it|that)|change (?:it )?to)\s+(\d+|one|two|three|four)", t
    )
    if change:
        if len(items) != 1:
            return answer("clarify", "Which dish should I change the quantity for?")
        await tool(
            "update_cart",
            dish_id=items[0]["id"],
            quantity=number(t, r"(?:it |that |to )(\w+)"),
            max_total=state.get("limit"),
        )
        return await review(ctx)
    pick = re.fullmatch(r"(?:add|choose|option) (\d+)", t)
    if pick:
        options = state.get("options", [])
        if not 1 <= int(pick[1]) <= len(options):
            return answer("clarify", "Which dish would you like me to search for?")
        d = options[int(pick[1]) - 1]
        if items and items[0]["restaurant_id"] != d["restaurant_id"]:
            state.pop("options", None)
            state["switch"] = {
                "items": {i["id"]: i["quantity"] for i in items},
                "dish": d,
                "expires": time.time() + 300,
            }
            return answer(
                "switch",
                f"Replace your entire ₹{bag['total']} bag from {bag['restaurant']} "
                f"with {d['quantity']} × {d['name']} from {d['restaurant']} "
                f"for ₹{d['quantity'] * d['price']}? Say “switch restaurant” to replace it or “no” to keep your bag.",
            )
        await tool(
            "add_to_cart",
            dish_id=d["id"],
            quantity=d["quantity"],
            max_total=state.get("limit"),
        )
        return await review(ctx, d.get("reasons"))
    restaurant = re.fullmatch(r"menu (r[0-9]{3})", t)
    if restaurant or t in (
        "menu",
        "browse menus",
        "restaurants",
        "show restaurants",
        "browse restaurants",
        "other restaurants",
        "show other restaurants",
    ):
        state.pop("options", None)
        if not items:
            state.clear()
        current = items[0]["restaurant_id"] if items else None
        rid = (
            restaurant[1].upper() if restaurant else (current if t == "menu" else None)
        )
        limit = tighter_limit(ctx.budget, state.get("limit"))
        if not rid:
            found = await tool(
                "search_restaurants",
                diet=state.get("diet"),
                exclude_allergens=state.get("exclusions", []),
                max_price=limit,
            )
            places = [
                {
                    **{k: r[k] for k in ("id", "name", "rating", "cuisine")},
                    "current": r["id"] == current,
                }
                for r in found["restaurants"]
            ]
            message = "Choose an open restaurant."
            if current:
                message = f"Your bag is with {bag['restaurant']}. Explore other menus freely. I’ll ask before replacing your bag."
            return answer(
                "restaurants",
                message if places else "No open restaurants match your preferences.",
                restaurants=places,
            )
        menu = await tool("get_menu", restaurant_id=rid)
        switching = bool(current and rid != current)
        subtotal = 0 if switching else bag["total"]
        options = [
            {**d, "restaurant": menu["name"]}
            for d in menu["matches"]
            if c.diet_ok(d, state.get("diet"))
            and not set(state.get("exclusions", [])).intersection(d["allergens"])
            and (not limit or d["price"] + subtotal <= limit)
        ]
        state["options"] = options
        hint = "Choose a dish."
        if switching:
            hint = "Choose a dish to review a switch. Your current bag stays until you confirm."
        return answer(
            "menu",
            menu["name"]
            + (" · " + hint if options else " · No more dishes fit this bag’s limits."),
            switching=switching,
            options=options,
        )
    return {"bag": bag}


async def plan(turn: Turn, runtime: Runtime[Context]):
    ctx = runtime.context
    ctx.state.pop("options", None)
    return {"filters": await interpret(ctx.text, ctx.meta)}


def tighter_limit(*limits):
    return min((limit for limit in limits if limit is not None), default=None)


async def search(turn: Turn, runtime: Runtime[Context]):
    ctx = runtime.context
    t, state, tool, meta = ctx.text, ctx.state, ctx.tool, ctx.meta
    bag, f = turn["bag"], turn["filters"]
    items = bag["items"]
    if (
        not f.query
        and not f.preference
        and not f.cuisine
        and f.min_spice == 0
        and f.max_spice == 5
        and not (
            f.max_price
            or f.diet
            or f.max_eta_minutes
            or re.search(r"lunch|dinner|breakfast|recommend|surprise|khaana", t)
        )
    ):
        return answer(
            "clarify", "What kind of food sounds good, or what’s your budget?"
        )
    browse = browsing(t)
    swap = not browse and bool(re.search(r"swap|replace|less spicy|milder", t))
    if swap:
        candidates = [
            d
            for d in items
            if d["name"].split(" (")[0].lower() in t
            or any(w in t.split() for w in d["name"].lower().split() if len(w) > 3)
        ]
        if len(items) == 1:
            candidates = items
        if len(candidates) != 1:
            return answer("clarify", "Which item in your bag should I replace?")
        old = candidates[0]
        f.quantity = old["quantity"]
        if "less spicy" in t or "milder" in t:
            f.query = ""
            f.max_spice = old["spice_level"] - 1
            if f.max_spice < 0:
                return answer(
                    "refused", "That dish is already at the lowest spice level."
                )
        elif " for " in t or " with " in t:
            f.query = parse(re.split(" for | with ", t)[-1]).query
    if items and (not swap or len(items) > 1):
        f.restaurant_id = items[0]["restaurant_id"]
    if not items:
        state.pop("limit", None)
        state.pop("exclusions", None)
        state.pop("diet", None)
    f.exclude_allergens = sorted(set(state.get("exclusions", []) + f.exclude_allergens))
    state["exclusions"] = f.exclude_allergens
    if state.get("diet"):
        order = [None, "nonveg", "eggetarian", "veg", "jain"]
        f.diet = max((f.diet, state["diet"]), key=order.index)
    state["diet"] = f.diet
    limit = tighter_limit(ctx.budget, state.get("limit"), f.max_price)
    state.update(limit=limit, options=[])
    if limit:
        remaining = (
            limit - bag["total"] + (old["quantity"] * old["price"] if swap else 0)
        )
        if remaining < 1:
            raise s.Problem("Your bag uses the whole budget.")
        f.max_price = remaining
    found = await tool("search_restaurants", **f.model_dump(exclude_none=True))
    meta["retrieval"] = found["retrieval"]
    options = [
        {**d, "restaurant": r["name"]}
        for r in found["restaurants"]
        for d in r["matches"]
        if not swap or d["id"] != old["id"]
    ]
    options.sort(key=lambda d: d["score"], reverse=True)
    if not options:
        reason = f"I couldn't find {f.query or f.cuisine or 'a dish'} matching your city, preferences and limits."
        if f.quantity > 1:
            reason += f" That's for {f.quantity} portions. Above ₹2,000 I’ll ask for a second yes."
        if not swap and (f.query or f.cuisine) and f.query != "vegan":
            alternate = await tool(
                "search_restaurants",
                **{**f.model_dump(exclude_none=True), "query": "", "cuisine": ""},
            )
            choices = [
                {**r["matches"][0], "restaurant": r["name"]}
                for r in alternate["restaurants"][:2]
            ]
            if choices:
                state["options"] = choices
                return answer(
                    "refused",
                    reason
                    + " Nothing added. Would you like one of these alternatives?",
                    options=choices,
                )
        return answer("refused", reason + " Would you like to try a different dish?")
    if browse or (f.preference and not f.query and not f.cuisine and not swap):
        distinct = {}
        for d in options:
            distinct.setdefault(retrieval.family(d["name"]), d)
        state["options"] = list(distinct.values())[:4]
        return answer(
            "options",
            "Here are my top matches. Pick a dish to add it.",
            options=state["options"],
        )
    return {
        "choice": options[0],
        "limit": limit,
        "replace": old["id"] if swap else None,
    }


async def edit(turn: Turn, runtime: Runtime[Context]):
    tool = runtime.context.tool
    d, limit, replace = turn["choice"], turn["limit"], turn["replace"]
    if replace:
        await tool(
            "update_cart",
            dish_id=d["id"],
            quantity=d["quantity"],
            replace_id=replace,
            max_total=limit,
        )
    else:
        await tool(
            "add_to_cart", dish_id=d["id"], quantity=d["quantity"], max_total=limit
        )
    return await review(runtime.context, d["reasons"])


def build_graph():
    graph = StateGraph(Turn, context_schema=Context)
    graph.add_node("commands", commands)
    graph.add_node("plan", plan)
    graph.add_node("search", search)
    graph.add_node("edit", edit)
    graph.add_edge(START, "commands")
    graph.add_conditional_edges(
        "commands", lambda t: END if "reply" in t else "plan", [END, "plan"]
    )
    graph.add_edge("plan", "search")
    graph.add_conditional_edges(
        "search", lambda t: END if "reply" in t else "edit", [END, "edit"]
    )
    graph.add_edge("edit", END)
    return graph.compile()


workflow = build_graph()


async def respond(uid, text, state, tool, meta, budget):
    ctx = Context(uid, text.strip().casefold().strip(".!? "), state, tool, meta, budget)
    meta["steps"] = []
    reply = None
    async for changes in workflow.astream(
        {"bag": {}}, context=ctx, stream_mode="updates"
    ):
        for name, values in changes.items():
            meta["steps"].append(name)
            if "reply" in values:
                reply = values["reply"]
    if reply is not None:
        return reply
    raise s.Problem("Please try your request again.")


async def chat(app, uid, auth, text, emit=None):
    with s.db() as con:
        row = con.execute(
            "SELECT conversation,profile FROM users WHERE uid=?", (uid,)
        ).fetchone()
        state = json.loads(row["conversation"])
        budget = s.Profile.model_validate_json(row["profile"]).budget
    trace = []
    timings = []
    meta = {"mode": "local"}
    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), headers={"Authorization": auth}
        ) as http,
        streamable_http_client("http://127.0.0.1:8000/mcp", http_client=http) as (
            read,
            write,
            _,
        ),
        ClientSession(read, write) as session,
    ):
        await session.initialize()

        async def tool(name, **args):
            trace.append(name)
            start = time.perf_counter()
            if emit:
                emit({"event": "tool", "name": name})
            result = await session.call_tool(name, args)
            timing = {
                "name": name,
                "ms": round((time.perf_counter() - start) * 1000, 1),
                "ok": not result.isError,
            }
            timings.append(timing)
            if emit:
                emit({"event": "finished", **timing})
            if result.isError:
                raise s.Problem(result.content[0].text.split(": ", 1)[-1][:240])
            return result.structuredContent

        try:
            response = await respond(uid, text, state, tool, meta, budget)
        except (s.Problem, ValidationError) as exc:
            message = (
                "Please check quantities and limits."
                if isinstance(exc, ValidationError)
                else str(exc)
            )
            response = {"action": "refused", "message": message}
    with s.db(True) as con:
        con.execute(
            "UPDATE users SET conversation=? WHERE uid=?", (json.dumps(state), uid)
        )
    return {**response, "trace": trace, "timings": timings, **meta}


async def events(uid, oid):
    previous = None
    while True:
        order = c.lookup(uid, oid)
        if previous != order.status:
            yield "data: " + order.model_dump_json() + "\n\n"
            previous = order.status
        if previous in ("CANCELLED", "DELIVERED"):
            break
        await asyncio.sleep(1)
