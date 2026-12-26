# Architecture
```mermaid
flowchart LR
  UI[Web app] -->|REST, streamed NDJSON| API[FastAPI]
  Ext[MCP client / Inspector] -->|Streamable HTTP /mcp| MCP[MCP server]
  API --> Agent[agent.py: safety words + confirmations] --> AI[ai.py Groq model] 
  Agent --> Rules[rules fallback]
  Agent --> Service
  API --> Service
  MCP --> Service[service.py]
  Service --> Safety[safety.py]
  Service --> DB[(SQLite)]
```
The web agent calls the same service functions as the MCP tools, in process (not over MCP): one code path, no extra network hop.

## Data model
users(diet, allergens, budget, city), tokens(hash, expires), restaurants, dishes (normalised JSON),
cart(user, dish, qty 1-20), confirmations(user, cart snapshot, expires, used), orders(unique confirmation_id, snapshot, placed, cancelled).

## API
POST /api/eval/token (open), /api/signup, /api/login, /api/chat, /api/confirm; GET/PUT /api/me; GET /api/cart, /api/order; /mcp.

## Authentication
scrypt password hashes; random bearer tokens stored as SHA-256. Every query is scoped to the token's user.
Static tokens, not OAuth.

## Safety design
- Missing allergen data blocks the dish for any user with allergies. Unverified diet tags block too.
- Unknown opening status counts as closed. `is_open=false` always refuses; `open_hours` is enforced in IST (including past midnight) only when `ENFORCE_HOURS=1`.
- An allergy the dataset does not track blocks every dish.
- Delivery time = dish prep time + straight-line distance at 25 km/h from the user's location or city centre.
- Rules are re-checked at add, preview and place. Requests can tighten a profile, never loosen it.
- Confirmation: 5 minutes, single use, bound to user and cart snapshot, consumed in one transaction.
- Over ₹2000 needs a second flag. The budget is a hard block on the order total.
- An allergy stated in chat removes failing cart items and voids pending previews. It lasts until the server restarts;
  save it in preferences to keep it.
- Descriptions are never stored or returned, so injected instructions cannot reach a model.
- The web LLM has no place_order tool; placement needs the user's button or "confirm" message.
- External MCP clients can call place_order, so their own approval prompt is the human check.
  The server cannot prove a person approved.

## Trade-offs
Rule-based default (free, predictable, narrow). SQLite (simple, single server). Status derived from time (no worker process).

## Update: AI agent and security
- `agent.chat` handles allergy statements (saved to the profile) and confirmations in code before any engine runs. `ai.py` lets a model choose
  among 7 tools (no `place_order`); arguments are whitelisted, results are shortened, and replies containing prices or "order placed" claims not
  found in tool results are replaced. On provider errors or rate limits it falls back to the rules engine (without re-running actions).
- Over ₹2,000: the first `place_order` call is refused and records that the user was asked; a later call with the same ID and `confirm_high_value=true` places it. No password. The flag is ignored on the first call and a blind retry without it is refused.
- Every cart, profile or allergy change voids pending confirmations. City and 30 km radius are checked at add, preview and place.
- Live Groq behaviour is untested in this build environment.

## Update (v6)
- `/api/eval/token` returns only `{"token"}`. Each eval user gets a random password nobody sees; none is needed.
- Rate limits key on `limits.client_ip`: the socket peer, unless the peer is in `TRUSTED_PROXIES`, in which case the rightmost non-proxy
  `X-Forwarded-For` entry is used. uvicorn's own proxy-header rewriting is disabled (`--no-proxy-headers`) so there is one trust decision.
- Evaluator: PASS / FAIL / UNAVAILABLE. Alternatives are recorded (`alternatives_offered`, `alternative_accepted=false`) and never ordered.
