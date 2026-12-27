# How Twiggy Genie works

```text
Browser chat ── POST /api/chat ── Genie planner ── MCP ClientSession ──┐
External assistant ────────────────────── Streamable HTTP /mcp ────────┤
                                                                      ▼
                                                         FastMCP tools
                                                                      │
Browser profile, cart, orders ────── REST ─────────────────────────────┤
                                                                      ▼
                                                  Commerce rules + user identity
                                                        │               │
                                               JSON catalogue       SQLite
                                                                       │
Chat tracking ◀────────── authenticated SSE ◀────────────── simulated clock
```

## Where each decision lives

* **store.py** stores Argon2 password hashes, digests of random bearer tokens, the profile and the current cart and conversation for each user. Order rows carry an owner and receipt. A guest has no login. A token is scoped to one account for 24 hours.
* **commerce.py** indexes the provided catalogue by its original IDs. Only selected restaurant fields are exposed. Descriptions never reach the model, browser or MCP output. Prices and allergens come from catalogue records. The server rebuilds the bill on mutation, preview and placement.
* **server.py** serves FastAPI, static files and the Python MCP SDK. The MCP middleware resolves the token into request-scoped identity. Tools take no user ID argument. Both REST and MCP reach the same Python services. The embedded client uses the actual MCP protocol via an ASGI transport. External clients use the HTTP socket.
* **genie.py** translates a request to typed filters, asks questions, chooses tools and stores a pending preview. Only search planning can use the optional provider. The model has no checkout tool in its prompt. Direct confirmation phrases and edits follow explicit code paths. Chat turns use process-local locks to limit overlapping edits. The ten tools have typed response schemas.
* **frontend/** contains the React, Vite and TypeScript client. The browser requests an SSE response to POST /api/chat. The server emits tool starts, timings and a final reply. Non-streaming clients receive JSON. Order status uses a separate authenticated event stream. A past single-dish order can be recalled and must be previewed again.

## Retrieval and personalization

1. Apply city, restaurant availability, diet, listed allergens, price, spice, ETA and mandatory dish filters. Preserve every ID. The dataset includes spice 0, so unrestricted menus start at zero.
2. Keep explicit name matches strict. Reviewed aliases cover all 46 dish families. Where a taste preference has matching tags among eligible options, limit suggestions to those matches. No ranking signal can override eligibility.
3. When a text query has multiple eligible families, combine BM25 and cosine similarity over mean-pooled, normalized 384-dimensional Indic-E5 vectors. Each channel contributes 90 / (8 + rank). Equal values share a rank. The small family set allows exact matrix multiplication. Use BM25 alone for a single family, a missing or disabled index, or an encoder failure. Structured requests can run with filters alone.
4. Add a history boost from the latest 20 orders. Each non-cancelled order contributes at most once per family and cuisine, weighted by 0.8 raised to its recency index. Family and cuisine bonuses are capped at eight and four points respectively. These are manual weights. Return reasons from actual profile, history and listing fields.

## LangGraph execution

Each chat turn starts at `commands`. Menu browsing, edits, explicit consent and tracking can finish there, even with a provider outage. Otherwise `plan` returns Pydantic filters and `search` checks the bag and remaining limits, then calls the MCP search tool. Search can return a clarification, choices or a refusal. A concrete match can reach `edit` for a cart mutation and a new preview. There is no edge from planning to placement. The graph is compiled once. A fresh runtime context binds each request to an authenticated MCP session. SQLite holds conversation state across requests.

## A concrete decision

A vegetarian in Bengaluru asks for a spicy dish under ₹300, excluding peanuts, within 30 minutes. Filters require spice level 4 or 5 and apply to the requested quantity. The selected D2114 costs ₹272. Its 12-minute prep and six-minute travel estimate yield 18 minutes. A second portion costs ₹544 and is rejected before the edit is saved. The original bag survives.

The base score is 10 × rating − 0.22 × ETA − price / 75, before query and history boosts. Restaurant sorting also considers restaurant rating. Travel approximates local distance in kilometres at 25 km/h and rounds up. The longest prep time sets the ETA for a single-restaurant order. There are no hidden delivery fees. The dataset’s is_open field determines availability. A nonveg profile permits all diets, eggetarian permits egg and vegetarian, and Jain requires both vegetarian and Jain flags.

## Why confirmation lives in code

Users can browse other menus while keeping a single-restaurant bag. For dishes at the current restaurant the budget covers the combined total. For a different restaurant it covers the replacement alone. Choosing that dish creates a five-minute switch prompt containing the original item IDs and quantities. On consent, `update_cart` checks that snapshot under the write lock and validates the replacement before writing. A stale or invalid switch leaves the bag intact. The new checkout preview needs its own approval.

Preview stores a random ID with the caller, exact items, address, total, ETA and expiry. Any cart edit or later preview invalidates it. Placement acquires a SQLite write transaction, verifies the current quote and recomputed bill, records the order, then clears cart and quote atomically. Two simultaneous attempts have one winner. Genie asks twice above ₹2,000. An external assistant supplies a second-confirmation flag, so the service cannot independently verify the human conversation. A real payment product would need a separate trusted approval surface.

The lifecycle derives from the timestamp. Each simulated minute takes three seconds by default. Acceptance occurs at minute one, preparation at three, dispatch at the longest prep time and delivery at ETA. Cancellation is allowed through acceptance. Set SECONDS_PER_MINUTE to a positive number to change the demo speed.

## Limits and next experiments

SQLite keeps setup simple and supports this single-instance demo. Moving to multiple replicas would require shared transactional storage and cross-worker turn coordination. City-centre coordinates are a fallback, with no address geocoding. Menu labels are simulated and provide no real-world allergy assurance. The local parser covers common dish requests, basic Hinglish phrases and edits. It can miss unfamiliar foods, negation and compound requests. Saved profile constraints remain authoritative. Use a live provider and paraphrased multi-turn tests before making broader claims.

One of the 40 recorded first turns used both rankers. The corpus repeats 13 English phrasings. [The separate preference check](compare_search.py) bypasses the chat planner and compares the top three distinct dish families against hand-picked targets. Test unseen multi-turn requests before drawing conclusions about chat quality.
