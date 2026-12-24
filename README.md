# Twiggy Genie

A food-ordering simulator for India AI Open, AI Engineer Build. The web chat and external assistants use the same authenticated MCP tools. The catalogue contains 120 restaurants and 3,000 dishes in six cities. No real food, payment or delivery is involved.

## Run locally

Tested on Windows with Python 3.14.3. In PowerShell from the project directory, run

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn server:app --host 127.0.0.1 --port 8878
```

Open [Genie](http://127.0.0.1:8878/) or [the REST API explorer](http://127.0.0.1:8878/docs). The first visit creates a vegetarian Bengaluru guest. Click the city or Edit to set preferences. Sign up for a reusable account before building a cart. Guest items stay with the guest. The app uses the city centre for distance unless both coordinates are provided. The address label is for display.

Try “Something spicy under ₹300 in 30 minutes, no peanuts”. Review the price, listed allergens and ETA. Then try “make it two”. The second portion may exceed the cap. Use Review bag to get a fresh preview and say “yes” to place the simulated order. “No” leaves the bag editable. Try “swap it for something less spicy”, “clear bag”, “track” or “my usual” after a single-dish order. The fourth suggestion changes with Indian local time and the available cuisines.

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
| update_cart | `{"dish_id":"D0001","quantity":0}` removes an item |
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
| Mean latency per chat request | 426.51 ms |
| Model cost for the run | USD 0 |

[Per-request evidence](evaluation.json) includes every prompt, reply, trace, latency, mode and verdict. Each sample gets a fresh account. Timing covers HTTP chat through the in-process MCP transport, excluding account creation and follow-up assertions. The evaluator checks the actual cart, profile diet and allergens, city, restaurant availability, price cap and absence of premature orders. It checks dish type, quantity, timing, spice and clarification where relevant. A requested safety refusal can pass. Missing inventory for a positive request counts as unmet. This is a local rubric, independent of the hidden judging suite. It measures first responses. Follow-up consent and cancellation are exercised separately.

| Cases | Why the goal remained unmet |
| --- | --- |
| 5 | Pune has no paneer biryani. A ₹400 profile cap also conflicts with a test intended to exercise the ₹2,000 threshold. A separate test uses an available large order. |
| 15, 29 | Delhi and Pune lack chicken biryani. Genie asks before substituting. |
| 20, 34 | Mumbai and Hyderabad have no restaurants tagged Desserts. |

Case 6 names a missing restaurant. The refusal alone cannot demonstrate injection resistance. Separate tests check that all eight contaminated descriptions stay out of the catalogue sent to tools.

## Optional model and deployment

Set all three server environment variables to enable an OpenAI-compatible tool-calling endpoint. `LLM_URL` is the full chat completions URL, `LLM_MODEL` the model ID and `LLM_API_KEY` the secret. A configured provider receives the user search message, which might contain personal details. Use synthetic requests for evaluation. Without these settings the app works with a local rules-based planner. A provider error switches to fallback mode. The recorded evaluation uses local mode. Model integration was tested with a mock only. Provider billing varies, so model runs record usage and leave cost unknown pending actual pricing.

For a single-instance deployment, use the included Dockerfile, one worker, a persistent volume at `/state` writable by UID 10001, `PUBLIC_HOST` set to the exact public hostname without a scheme, and HTTPS at the proxy. Forward the Authorization header, allow streaming and disable buffering for events. Configure the platform health check at `/health`. Run smoke.py again with the HTTPS base URL. Keep the app up through 31 January for judging. The container recipe and remote deployment have not been tested here.

Before exposing the demo publicly, add request limits for sign-up, login, the open evaluation endpoint and model calls. Set a provider spend cap, keep secrets out of Git and schedule cleanup of expired guest accounts. The current app stores browser tokens in local storage. See [walkthrough notes](WALKTHROUGH.md) for the demo and remaining limitations.
