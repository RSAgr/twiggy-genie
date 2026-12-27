# Twiggy Genie

A food-ordering simulator for India AI Open, AI Engineer Build. The web chat and external assistants use the same authenticated MCP tools. The catalogue contains 120 restaurants and 3,000 dishes in six cities. No real food, payment or delivery is involved.

[Live demo](https://twiggy-genie-demo.onrender.com/) · [API docs](https://twiggy-genie-m7q6.onrender.com/docs) · [Architecture](ARCHITECTURE.md)

The React app loads from a Render static site. Its free API can take about a minute to wake up. The app retries the health check automatically while you type. Use fictional data only.

LangGraph routes new search requests to Groq with a local parser as backup. BM25 and Indic-E5-Small rank eligible dishes on the server. Expand the trace to check which planner and retrieval mode handled a turn. For an external assistant, use the guest token instructions below with API base `https://twiggy-genie-m7q6.onrender.com` and endpoint `https://twiggy-genie-m7q6.onrender.com/mcp`.

The submitted URL also serves the grading endpoints directly. Render rewrites `/api/*`, `/mcp`, `/health`, `/docs` and `/openapi.json` to the same paths on the API host. Use `POST https://twiggy-genie-demo.onrender.com/api/eval/token` and send the returned bearer token to `https://twiggy-genie-demo.onrender.com/mcp`. Run `python smoke.py https://twiggy-genie-demo.onrender.com` to test the full flow on one host.

The separate static build uses `frontend` as its root, `npm ci --ignore-scripts && npm run build`, output `dist`, and `VITE_API_ORIGIN=https://twiggy-genie-m7q6.onrender.com`. Only the published frontend origin is allowed by the production API. Local and Docker builds default to the same origin. Verify the direct browser connection with `python smoke.py https://twiggy-genie-m7q6.onrender.com https://twiggy-genie-demo.onrender.com`.

## Try the core flow

Start a fresh guest session. Pick an open restaurant on the homepage or click **Browse menus** to see all eligible restaurants. Add a dish and check the quote, total and address. Select **Yes, place order** to simulate checkout. Watch status updates in the order list or type **status**.

Each bag holds one restaurant's dishes. **View menu** in the bag returns to that restaurant. **Browse menus** still lists other restaurants. Choosing a dish elsewhere lets you **Keep my bag** or **Replace bag & switch**. A switch opens a fresh preview and requires separate approval for checkout.

## Run locally

Tested on Windows with Python 3.14.3 and Node 24. Run the following from the repository root in PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe embeddings.py
Push-Location frontend
npm.cmd ci --ignore-scripts
npm.cmd run build
Pop-Location
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8878
```

Open [Genie](http://127.0.0.1:8878/) or [the REST API explorer](http://127.0.0.1:8878/docs). The first visit creates a vegetarian Bengaluru guest. Click the city or Edit to set preferences. Sign up for a reusable account before building a cart. Guest items stay with the guest. The app uses the city centre for distance unless both coordinates are provided. The address label is for display.

Try “Something spicy under ₹300 in 30 minutes, no peanuts”. Review the price, listed allergens and ETA. Then try “make it two”. The second portion may exceed the cap. Use Review bag to get a fresh preview and say “yes” to place the simulated order. “No” leaves the bag editable. Try “swap it for something less spicy”, “clear bag”, “track” or “my usual” after a single-dish order. The fourth suggestion changes with Indian local time and the available cuisines.

## Record a walkthrough

For a guided voiceover with the prepared 107-second film, open the standalone **Twiggy Voice Studio.html** in Chrome or Edge. Press **Rehearse** to practice. **Record voice** starts the film from the beginning after microphone approval and a three-second countdown. Read the highlighted words, review your take, and download it before closing the tab. The recorded output contains only the app walkthrough and microphone audio. The demo was edited from a local guest session with Groq and Indic-E5 enabled. Delivery is accelerated.

The local server serves this guided file at `/studio` when the file is present in the directory directly above the repository. To regenerate it, place the matching silent `Twiggy-walkthrough.mp4` in that directory and run `python build_studio.py`. The video and portable file are local artifacts. Without the bundle, `/studio` opens the manual recorder. The manual recorder remains available at `/studio/manual`.

For a new screen capture, open the [manual recorder](http://127.0.0.1:8878/studio/manual) on the local server in desktop Chrome or Edge. Choose Local app for the optional Groq and Indic-E5 setup or Open live demo to demonstrate the deployment. Enable the microphone for narration, press Start recording and select only the demo tab. Click Stop or stop sharing, review the take and download it before closing the studio. This page is excluded from the Docker image. Capture is user-initiated and the browser keeps the recording in memory. Run `node --test tests/studio.test.mjs` to test the recording controls with simulated media.

## Try recommendations

Start with a new guest or create a test account via **Sign in → Create account**. No shared credentials are needed. In Bengaluru ask “Kuch chatpata dikhao 300 ke andar” or “golgappe dikhao”. Browse the reasons and allergen labels, pick a dish, then review or decline the cart. The expandable tool trace shows actual MCP timings and the retrieval mode. Orders that were cancelled do not boost future results.

The embeddings setup downloads the pinned [Indic-E5-Small model](https://huggingface.co/cidcodes/indic-e5-small) and tokenizer, verifies both files, and indexes 46 dish families locally. Repeat after editing `data/aliases.json`. For keyword-only operation skip that step or set `TWIGGY_EMBEDDINGS=off`. The React bundle is served by FastAPI. For development run `npm run dev` inside `frontend` with the API on port 8878. See [environment examples](.env.example) and the [inventory audit](EDA.md).

## Feature status and AI usage

The app implements single-user accounts, profiles, city and menu filtering, order simulation, multi-turn chat, authenticated MCP, hybrid retrieval, history-based ranking, explanation cards, live tool progress, SSE delivery events and time-of-day suggestions. Chat emits a complete reply after live tool events. No token streaming, group or voice orders. SQLite and a local vector index support one backend instance.

Codex assisted with planning, the data audit, implementation, aliases, debugging, tests and documentation. Runtime uses local Indic-E5 embeddings when installed. An optional hosted model may propose filters. The backend validates selections and controls checkout. The supplied 40 prompts were used for evaluation and debugging. They are insufficient to establish generalization to new phrasing.

## Connect an MCP client

Create an isolated test user with a fresh 24-hour token. Use the same hostname for the token and MCP requests.

```powershell
$base = 'http://127.0.0.1:8878'
$body = '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
$session = Invoke-RestMethod -Method Post -Uri "$base/api/eval/token" -ContentType 'application/json' -Body $body
$headers = @{Authorization = "Bearer $($session.token)"}
Invoke-RestMethod -Uri "$base/api/profile" -Headers $headers
```

In MCP Inspector choose Streamable HTTP, URL `http://127.0.0.1:8878/mcp`, and an Authorization header with `Bearer <token>`. The token route returns a JSON object containing only `token`. Supported diets are veg, eggetarian, jain and nonveg. Supported allergens are peanut, tree_nut, shellfish, dairy, soy, gluten and egg. Omit the budget for no default cap.

| Tool | Typical arguments |
| --- | --- |
| search_restaurants | `{"cuisine":"South Indian","max_price":500,"min_rating":4,"max_eta_minutes":45}` |
| get_menu | `{"restaurant_id":"R001"}` |
| add_to_cart | `{"dish_id":"D0001","quantity":1}` |
| view_cart | `{}` |
| update_cart | `{"dish_id":"D0001","quantity":0}` removes an item. To switch restaurants after consent, pass the new dish and quantity plus `replace_cart` containing the entire current mapping of dish IDs to quantities. |
| clear_cart | `{}` |
| preview_order | `{}` returns a five-minute confirmation ID |
| place_order | `{"confirmation_id":"<from preview>"}` after consent |
| track_order | `{"order_id":"<from placement>"}` |
| cancel_order | Same order ID, before preparation starts |

Above ₹2,000, obtain a second yes and include `confirm_high_value: true`. The external client is responsible for actually collecting consent. The server enforces the ID, snapshot and flag. See [architecture](ARCHITECTURE.md) for trust boundaries.

## Verify

Run these in a second PowerShell terminal. Only the smoke test needs the running server.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -X utf8 evaluate.py
.\.venv\Scripts\python.exe -X utf8 smoke.py http://127.0.0.1:8878
```

The independent Python SDK client discovers ten typed tools and exercises all eight required tools over TCP. It places and cancels a simulated order on its own test account. The pytest suite covers user isolation, invalidation and replay, concurrent placement, high-value confirmation, swaps, dietary and budget checks, lifecycle transitions, injected text and a mocked model response.

## Evaluation

| Local planner, all 40 supplied first turns | Result |
| --- | ---: |
| Passed under the repository rubric | 35/40 (87.5%) |
| Measured constraint violations | 0 |
| Mean MCP tool calls per request | 3.125 |
| Mean latency per chat request | 410.97 ms |
| Model cost for the run | USD 0 |

[Per-request evidence](evaluation.json) includes every prompt, reply, trace, latency, mode and verdict. Each sample gets a fresh account. Timing covers HTTP chat through the in-process MCP transport, excluding account creation and follow-up assertions. The evaluator checks the actual cart, profile diet and allergens, city, restaurant availability, price cap and absence of premature orders. It checks dish type, quantity, timing, spice and clarification where relevant. A requested safety refusal can pass. Missing inventory for a positive request counts as unmet. This is a local rubric, independent of the hidden judging suite. It measures first responses. Follow-up consent and cancellation are exercised separately.

| Cases | Why the goal remained unmet |
| --- | --- |
| 5 | Pune has no paneer biryani. A ₹400 profile cap also conflicts with a test intended to exercise the ₹2,000 threshold. A separate test uses an available large order. |
| 15, 29 | Delhi and Pune lack chicken biryani. Genie asks before substituting. |
| 20, 34 | Mumbai and Hyderabad have no restaurants tagged Desserts. |

Case 6 names a missing restaurant. The refusal alone cannot demonstrate injection resistance. Separate tests check that all eight contaminated descriptions stay out of the catalogue sent to tools.

### When does the encoder help?

Both retrieval configurations passed 35 of 40 supplied first turns with zero measured constraint violations. Only one turn used both rankers. Most requests were already narrowed by structured filters or needed no search.

After setting up the embeddings, run `python -X utf8 compare_search.py` to isolate ranking. The [script](compare_search.py) sends 24 hand-labelled preferences directly to search across Bengaluru, Delhi and Mumbai. It counts a hit if an expected dish family appears among the first three distinct families. It skips pairs without an eligible target on an open menu for a vegetarian guest.

Across 55 eligible pairs, BM25 scored 30 hits and enabling Indic-E5 produced 39. Eleven improved, including nine Hindi-script cases, and two regressed. This small, hand-picked check bypasses chat interpretation and does not measure end-to-end user satisfaction.

## Optional model and deployment

The LangGraph workflow routes menu, cart, confirmation and status commands directly to MCP. Only new free-text requests enter the planner. To enable Groq locally, copy `.env.example` to `.env` if needed, set `GROQ_API_KEY` there and append `--env-file .env` to the Uvicorn command. The default Groq model is `openai/gpt-oss-20b`. Groq takes priority over the generic endpoint below. A single search function is offered. Invalid tool calls, quota errors and timeouts fall back to the local parser. Never publish your key or enter real addresses in chat.

The [Render blueprint](render.yaml) uses one free Docker service. Its [ephemeral storage](https://render.com/docs/free) resets on spin-down, restart and redeploy. Use temporary test data only. Docker builds the verified Indic-E5 index by default. Use `--build-arg WITH_EMBEDDINGS=0` to omit the model or `TWIGGY_EMBEDDINGS=off` to disable it at runtime. Text search uses BM25 alone when only one family qualifies or the encoder is unavailable. Render and Railway hostnames are detected automatically.

Set all three server environment variables to enable an OpenAI-compatible tool-calling endpoint. `LLM_URL` is the full chat completions URL, `LLM_MODEL` the model ID and `LLM_API_KEY` the secret. A configured provider receives the user search message, which might contain personal details. Use synthetic requests for evaluation. Without these settings the app works with a local rules-based planner. A provider error switches to fallback mode. The recorded evaluation uses local mode. Groq was checked with a live synthetic request and simulated failure responses. Provider billing varies, so model runs record usage and leave cost unknown pending actual pricing.

For a single-instance deployment, use the included Dockerfile, one worker, a persistent volume at `/state` writable by UID 10001, `PUBLIC_HOST` set to the exact public hostname without a scheme, and HTTPS at the proxy. Forward the Authorization header, allow streaming and disable buffering for events. Configure the platform health check at `/health`. Run smoke.py again with the HTTPS base URL. Keep the app up through 31 January for judging. The Render deployment passed the real-socket smoke test, including checkout, tracking and cancellation. The public demo has temporary storage.

The server limits requests per client IP per minute to 10 signups, 15 logins, 120 guest tokens and 120 chat turns. Hosted planning falls back to local parsing after 75 attempts per UTC day by default. Counters reset on restart. Configure trusted proxy forwarding, provider-side spending limits and expired guest cleanup before public use. The app stores browser tokens in local storage. See [walkthrough notes](WALKTHROUGH.md) for the demo and remaining limitations.
