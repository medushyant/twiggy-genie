# How to check Twiggy Genie

The [live application](https://twiggy-genie-wrlg.onrender.com) simulates ordering. Use fictional account and delivery details. The [README](../README.md) covers startup, login, bearer tokens and MCP Inspector. [Architecture](../ARCHITECTURE.md) explains where the checks run.

## Browser regression check on 27 December 2026

Order tracking may report PLACED before the cart finishes refreshing. A fast click used to send a cancellation while the chat was busy and lose it. The button now stays disabled until the chat can accept another action. The optional [browser check](../check-ui.cjs) holds the cart request, checks the disabled state, releases it and verifies that the simulated order is cancelled. It runs in a new guest session. The Python web server has no Node dependency.

With the app running locally on port 8174, install Playwright in a temporary directory.

```sh
tools_dir="$(mktemp -d)"
npm install --prefix "$tools_dir" playwright@1.66.1
"$tools_dir/node_modules/.bin/playwright" install chromium
NODE_PATH="$tools_dir/node_modules" node check-ui.cjs
NODE_PATH="$tools_dir/node_modules" node check-bonus.cjs
```

## Bonus checks on 27 December 2026

[Browser checks](../check-bonus.cjs) use two independent guest sessions to join a link, contribute, review and cancel. A separate browser simulates speech events and verifies the outgoing read-aloud text, quantity edit and decline. This tests the application wiring. For a device check, use a supported browser with a microphone, speak a request, review the transcript, press **Send** and listen to the preview. Disable **Read replies aloud** to stop playback.

[Backend checks](../test_bonus.py) cover late edits, host-only merge, expired links, guest withdrawal, profile changes, allergy and budget blocks, Hinglish consent, weather ranking and the time-only fallback. One test exposed an ambiguous search. “Dosa from Chaat Hub 1” incorrectly matched chaat in the kitchen name. The planner now separates the kitchen from the dish before keyword matching.

## Browser and transport checks on 26 December 2026

A fresh guest selected **Spicy veg under ₹300** and received a ₹114 preview. The hosted browser flow then placed and cancelled the simulation. A separate session checked quantity changes, a failed edit, re-preview and decline. In that second path two servings cost ₹228. A third would exceed the cap. The earlier preview no longer allowed an order.

Run from the project root with the Python environment active. The smoke test creates two disposable users and one simulated order on the named service. On 27 December the second SDK client saw an empty cart and could neither use the first user’s approval nor track or cancel the first user’s order. The owner could still place, track and cancel it.

```sh
python -m pytest -q
python smoke.py https://twiggy-genie-wrlg.onrender.com
```

| Check | Evidence and expected outcome |
| --- | --- |
| Catalogue and profile | [Catalogue tests](../test_catalogue.py) validate the supplied records. Vendor descriptions are excluded from planning. The profile and temporary limits constrain the cart. |
| Multi-turn chat | [Chat tests](../test_chat.py) check quantity limits, exclusions and consent. Adding **in 30 minutes** to the original request selects a different ₹272 option. A second serving is blocked in that case. |
| Remote tools | [Official SDK smoke test](../smoke.py) discovered eight typed tools over Streamable HTTP. It rejected a disallowed dish, missing and superseded confirmations, and reuse of a spent confirmation. A valid order could be tracked and cancelled. |
| Ownership and expiry | [Checkout tests](../test_checkout.py) check another user's access, stale previews, the 180-second deadline, concurrent placement and late cancellation. A ₹2,058 order exercises the second approval. |
| Order status | Leave a simulated order active to follow PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. Only the first two stages permit cancellation. |

## Interpreting the sample run

[The scorer](../evaluate.py) creates isolated profiles and calls the HTTP chat endpoint. It compares the resulting actions and cart with the catalogue and intent conditions. Use a local service for the full run. The command writes [evaluation.json](../evaluation.json).

```sh
python evaluate.py http://127.0.0.1:8174
```

A fresh local run reproduced 35 successful tasks in 40 and zero measured constraint violations. A safe refusal can still miss a task's requested outcome.

| Case | Why the expected result was unavailable |
| --- | --- |
| 5 | Ten paneer biryanis would exceed the ₹400 budget in Pune. The request stops before any additional approval. |
| 15 and 29 | No eligible chicken biryani matched the respective Delhi and Pune requests. |
| 20 and 34 | No eligible dessert kitchen matched the price and profile in Mumbai and Hyderabad. |

The planner handles a bounded set of phrases. This evaluation measures those samples, including repeated patterns. It cannot establish accuracy on arbitrary speech. The next improvement would be to offer an eligible alternative and ask the user to choose before editing the cart.
