# Twiggy Genie

[Open the simulation](https://twiggy-genie-wrlg.onrender.com) · [Commerce API](https://twiggy-genie-wrlg.onrender.com/docs) · [Architecture and data model](ARCHITECTURE.md) · [Evaluation results](evaluation.json)

Genie searches 120 restaurants and 3,000 dishes in six cities. It shows its tool calls, keeps a live cart and asks permission before placing a simulated order. No payments or deliveries are real.

![Bengaluru kitchens and dishes for a vegetarian guest](docs/discover.png)

## Try it

A fresh private window creates a vegetarian guest in Bengaluru with ₹500. This short walkthrough uses the supplied catalogue.

1. Ask **Spicy veg under ₹300**. The live cart shows one large Pav Bhaji for ₹114. The smaller budget now applies.
2. Type **make it two**. The total becomes ₹228. Type **make it three**. That would cost ₹342, so Genie keeps two servings and drops the pending approval. A stray **yes** cannot order them.
3. Type **preview**. Check the revised total, then say **yes** to place the simulated order. Follow the status updates or cancel before preparation. To decline instead, type **no**. **Clear cart** resets temporary limits. A profile change also clears the cart.

To browse manually, choose a dish or filter by price and ETA, then open a kitchen and add a serving. The city button opens delivery preferences, signup and login. Menus show dishes matching the profile. Checkout also checks the existing cart, any tighter chat limits and the combined price. Editing a cart invalidates its previous preview.

![Genie showing the tool trace, meal preview and cart before confirmation](docs/cart.png)

For a repeat login, select the city, choose **Sign up**, create a unique test username and a disposable password of at least ten characters, then log out and choose **Log in**. No shared credentials are needed. The free demo can take time to wake and resets local data on restart. Use fictional information.

## Try the bonus features

Start with an empty cart for each example.

| Feature | What to try |
| --- | --- |
| Voice in and out | In a supported browser over HTTPS, tap the mic, allow access and say “Spicy veg under 300 rupees”. Check the transcript and press **Send**. Dictation enables **Read replies aloud** when available. You can dictate “yes” after reviewing the total. Speech alone cannot submit an order. |
| Hinglish | Ask **Mujhe teekha veg 300 ke andar chahiye, moongfali ke bina**. Try **isko do kar do** to update the quantity, **cart dikhao** to check it, then **haan** or **nahi**. This is Roman Hindi with English, using a bounded phrase vocabulary. |
| Group orders | Choose **Group order**, select a kitchen and create a link. Open it in another browser profile. Use **+** on each device and watch the combined total. Only the host can choose **Move to cart & review** and approve the order. [See the guest view](docs/group.png). |
| Meal suggestions | Choose **Suggest for this weather** or ask **Mausam ke hisaab se kuch suggest karo**. Genie ranks eligible dishes for the current meal in India and local conditions. Without weather data it still ranks by time of day. |

Group links let anyone with the link view combined dishes and contribute under their own profile. Guests should set their dietary preferences before adding portions. A guest can leave and withdraw their portions before the host moves the draft to checkout. The link closes after 30 minutes, when the host edits their private cart or profile, or when the host ends or imports the group. The free demo may reset earlier if it goes idle. All portions go to the host’s delivery location.

Voice uses the browser’s [Web Speech API](https://developer.mozilla.org/en-US/docs/Web/API/Web_Speech_API). Support and available voices vary. The browser may process audio remotely. Twiggy receives the text you send. Weather data comes from [Open-Meteo](https://open-meteo.com/) or the [MET Norway hourly forecast](https://api.met.no/weatherapi/locationforecast/2.0/documentation) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The app uses city-centre coordinates and groups weather codes and temperature into simple categories.

## Run locally

Use Python 3.12. The first import checks the [supplied archive](https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip) against a pinned digest. For offline use, place the archive at `data/twiggy.zip`. The raw archive and local database are excluded from version control.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn server:app --host 127.0.0.1 --port 8174
```

See [.env.example](.env.example) for optional environment variables. Export settings before starting the process or supply a local file with `--env-file .env`. For another reverse proxy, specify the external hostname in PUBLIC_HOST. [Render configuration](render.yaml) uses its supplied port and hostname.

## Diagnose a running service

Before creating any test accounts, use these read-only checks. For the local service, change `BASE` to `http://127.0.0.1:8174`.

```sh
BASE=https://twiggy-genie-wrlg.onrender.com
curl -fsS --max-time 120 "$BASE/api/health"
curl -i --max-time 120 "$BASE/api/cart"
```

The health route needs no token and should return `{"ok":true,"restaurants":120,"dishes":3000}` once the service is ready. On the hosted free instance, the first visit may show Render's startup page; wait until health returns JSON before running the MCP inspector or smoke test.

The second request intentionally has no bearer header. Expect HTTP 401, `WWW-Authenticate: Bearer` and `{"detail":"Bearer token required"}`. This checks the protection of the cart without creating or modifying an account. If it occurs in an authenticated request, verify that your client uses the current token, not a logged-out or expired session. An HTTP 422 from a commerce operation is a separate rejection; read its JSON `detail` before attempting another edit or checkout. A working health response does not by itself prove authenticated ordering or checkout behavior; use the smoke test for that.

## Test an MCP client

Each POST to `/api/eval/token` creates a **new user**. The response contains a single token. Keep the value private and set it as the bearer header on every request. Supported diet values are veg, jain, eggetarian and nonveg. Use Bengaluru, Chennai, Delhi, Hyderabad, Mumbai or Pune.

```sh
BASE=https://twiggy-genie-wrlg.onrender.com
TOKEN=$(curl -fsS "$BASE/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}' \
  | python -c 'import json,sys; print(json.load(sys.stdin)["token"])')
npx -y @modelcontextprotocol/inspector --cli "$BASE/mcp" --transport http \
  --header "Authorization: Bearer $TOKEN" --method tools/list
unset TOKEN
```

In a graphical client choose **Streamable HTTP**, the URL `https://twiggy-genie-wrlg.onrender.com/mcp` and the same authorization header. Opening that endpoint in a plain browser tab without credentials returns 401.

| MCP tool | Try it with the profile above |
| --- | --- |
| search_restaurants | Filter using veg, cuisine, query, max_price, min_rating, max_eta or spice bounds |
| get_menu | Use restaurant_id R001 |
| add_to_cart | Use dish_id D0001 and quantity 1. Other modes are set, swap and clear |
| view_cart | Inspect the ₹343 total and ETA |
| preview_order | Display the snapshot and retain its confirmation_id for up to 180 seconds |
| place_order | After explicit consent, send the latest confirmation_id. Above ₹2,000 obtain a second confirmation after the server challenge and retry with the JSON boolean `"confirmed_again": true` |
| track_order | Use the returned order_id |
| cancel_order | Use that order_id before preparation begins |

The same 180-second deadline applies to both approvals. A fresh preview replaces the old ID and resets the challenge. At expiry, show a new preview and ask again. Both APIs reject strings and numbers in the confirmation flag. An ID consumed through MCP cannot be reused over HTTP.

## Tests and results

[Verification guide](docs/VERIFICATION.md) covers the browser journey, remote MCP checks and the five unfulfilled requests. On 27 December 2026, all 28 local tests passed and a fresh run reproduced the task count and violation count below. Timings come from the linked evaluation file.

Run these from a second terminal with the environment active. The last two commands need a running service. The evaluation writes a new local report and creates disposable accounts.

```sh
python -m pytest -q
python smoke.py http://127.0.0.1:8174
python evaluate.py http://127.0.0.1:8174
```

| Local HTTP sample run | Result |
| --- | ---: |
| Sample tasks completed | 35 / 40 (87.5%) |
| Measured constraint violations | 0 |
| Average MCP calls per task | 2.625 |
| Mean elapsed time including guest creation | 105.45 ms |
| External model charge | USD 0 |

The scorer runs all 40 supplied prompts, including repeated patterns. It checks the returned cart against the catalogue, user restrictions, budgets and prompt-specific expectations. Where required, it sends a separate yes turn. These are sample checks. They do not establish correctness for every phrasing.

Five requests missed their expected outcomes. Case 5 requests ten paneer biryanis on a ₹400 Pune budget. The hard ceiling prevents reaching the double-confirmation step. Cases 15 and 29 lack eligible chicken biryani in Delhi and Pune. Cases 20 and 34 lack eligible dessert kitchens under ₹150 in Mumbai and Hyderabad. The agent leaves the cart unchanged. A separate ₹2,058 test with an adequate budget exercises two confirmations.

## Feature status and AI usage log

- Implemented guest access, signup, login, profile filters, cart and order isolation, the commerce API, all eight typed MCP tools, confirmation expiry and replay protection, streaming chat, tool trace and SSE tracking.
- The planner is deterministic. It supports common ordering phrases, Roman Hinglish, time and weather suggestions, quantity edits and less-spicy swaps. “My usual” repeats one item from the latest non-cancelled order if the most recent order qualifies. Dictation and read-aloud depend on the browser. Group drafts use separate authenticated routes and the same checkout rules. No general-purpose language model runs at inference time.
- The menu uses original ImageGen cuisine illustrations and a locally served [Inter font](static/Inter-LICENSE.txt). Names, prices, ETA and availability come from the commerce API.
- Codex assisted with the service, interface, bonus features, tests, documentation and deployment checks. The quick-start budget example was corrected after replaying it against the live app and is now a regression test. A first version lost the requested price ceiling on a follow-up quantity edit. The fix stores temporary rules with the cart and checks them again during both web and MCP edits. [Chat tests](test_chat.py) cover the failed edit, decline and re-confirmation. [Checkout tests](test_checkout.py) cover races, cross-user denial, expiry, cancellation and replay. The [SDK smoke test](smoke.py) reaches the remote HTTP transport.
