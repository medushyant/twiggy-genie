# Twiggy Genie architecture

```mermaid
flowchart TD
  Browser[Browser with live cart] -->|Bearer + HTTP and SSE| API[FastAPI]
  Client[External MCP client] -->|Streamable HTTP at /mcp| Auth[Bearer identity]
  Auth --> Registry[FastMCP registry]
  API --> Planner[Genie language and consent policy]
  Planner -->|call_tool| Registry
  API -->|Commerce routes| Service[Shared cart and order service]
  Registry --> Service
  Service --> Catalogue[Verified catalogue without vendor prose]
  Service --> SQLite[(SQLite transactions)]
  SQLite -->|Status snapshots| API
```

## Data model

| Record | Identity and state |
| --- | --- |
| Restaurant and dish | Read-only maps keyed by supplied IDs. A dish references one restaurant. The catalogue loader omits descriptions altogether. |
| User | Integer primary key, optional unique login and Argon2 password hash, JSON profile, one cart of dish IDs to quantities, pending preview, expiry and second-confirmation state. A guest has no password login. |
| Session | SHA-256 digest of a random bearer token, user foreign key, 24-hour expiry. Logout deletes the digest. |
| Cart rules | One row per nonempty cart. Temporary diet, exclusions, price ceiling and ETA can tighten the profile. Clearing, ordering or saving the profile resets these temporary limits. |
| Order | Random ID, owning user, frozen cart snapshot, placement time and cancellation flag. Both user ID and order ID are checked for reads and changes. |

The HTTP middleware resolves the actor once for each request in a task-local context. No tool accepts an acting user ID. The web agent uses the same typed MCP tools in process, so it can stream the call names to the browser without another HTTP hop. The remote route uses the official stateless Streamable HTTP transport. State belongs to the authenticated account.

## Decision and confirmation boundaries

1. Resolve the request against the current cart and profile. Ask one question for an unclear dish or ambiguous edit. Resolve known food names, cuisines, quantities, basic Hinglish, price, spice and ETA. Vendor prose never enters the planner.
2. Filter eligible dishes in open kitchens in the delivery city. ETA is preparation plus the ceiling of great-circle travel minutes at 24 km/h. Coordinates default to the city centre. Ranking uses dish rating, price, then ETA. Explicit swaps replace the target in one transaction.
3. Each edit revalidates the entire cart, including its single-kitchen constraint. Writes take an immediate SQLite transaction. A failed edit leaves quantities unchanged. A new preview issues an opaque random ID valid for 180 seconds. Cart and profile changes revoke it.
4. Only an explicit affirmative turn can submit the pending chat preview. A different turn revokes it. Above ₹2,000 the first attempt records the need for another approval. The next attempt must supply the additional flag. An external client is responsible for presenting the preview and asking its user. The server can check protocol state, not what a client showed a human.
5. Placement validates owner, ID, expiry and contents inside one write transaction. It snapshots the order and consumes the preview before committing. Two concurrent attempts produce at most one order. Elapsed time advances the simulator through PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY and DELIVERED. Cancellation is possible only in the first two states. SSE sends changes to the browser.

## Trade-offs

The language planner uses explicit rules and catalogue retrieval. It has no generative model fee or model discretion over checkout. Unsupported wording, compound requests and missing menu items can require clarification. One cart per account means two tabs share edits. Use one active chat per account. SQLite suits the single-process demo. Multiple replicas would need a common transactional database, per-session conversation state and cross-process push. A continuously operated service would also need rate limits, guest cleanup, durable storage and monitoring.

The hosted free demo uses temporary storage. A restart can reset registered users and order history. Use fictional data. The dataset is a simulation. Its allergen labels cannot verify actual ingredients or cross-contact.
