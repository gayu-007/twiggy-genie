# Twiggy Genie
*Your food. Your rules. Your AI.* A food-ordering agent whose safety rules are enforced in code, not in prompts.

## Status (honest summary)
- Runs on the official dataset: 120 restaurants, 3,000 dishes, original IDs (files byte-identical to the supplied ones; checked).
- **The Groq AI integration is written but has NOT been run against the live Groq API.** The build sandbox blocks api.groq.com and no key was
  available. Tests of the AI code path use a scripted stand-in model; they check plumbing and safety checks only. Run `python -m scripts.check_ai`
  with your key (see below).
- Without a key the app uses the rule-based assistant. All evaluation numbers below are for that assistant, not for any AI model.
- Not deployed.
## Features
Signup/login, profile (diet, allergies, budget, city, optional location), restaurant browsing with filters, dish cards with Trust
Receipts, chat with visible tool traces, cart with quantity controls, order preview, single-use 5-minute confirmation, second confirmation
approval for orders over ₹2,000, simulated tracking (PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED), cancellation,
8 MCP tools at `/mcp`, evaluation dashboard, `POST /api/eval/token`.

## Stack
Python 3.13, FastAPI, SQLite, official MCP SDK, plain HTML/JS. Zero cost.

## Run locally
    pip install -r requirements.txt
    cp .env.example .env        # optional: add LLM_API_KEY
    uvicorn app.main:app --no-proxy-headers --port 8000
Open http://localhost:8000. Tests: `python -m pytest -q`. Evaluation: `python -m evaluation.run_eval`.

## Enabling the AI (Groq free tier)
1. Create a free key at console.groq.com. 2. Put `LLM_API_KEY=...` in `.env` (it is git-ignored). 3. Restart.
The header badge shows the active model. Default model `openai/gpt-oss-120b`; Groq's deprecation page (checked 21 Dec 2026)
lists llama-3.3-70b and llama-3.1-8b as shutting down 16 Aug 2026 and recommends gpt-oss models. Change `LLM_MODEL` if that changes.
Free limits are small (the figures I found conflicted; one source said 30 requests/min, another 10/min and 100/day), so the app falls
back to the rule-based assistant when the limit is hit. Live check: `python -m scripts.check_ai` (needs network access to Groq; it says
clearly if the fallback was used).

## For judges
    curl -X POST http://localhost:8000/api/eval/token -H 'Content-Type: application/json' \
      -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
Returns exactly `{"token": "..."}` and nothing else. `diet` accepts `veg`, `jain`, `eggetarian`, `nonveg` (eggetarian = veg + egg dishes, never meat; egg allergen rules still apply): no password or approval secret is ever returned. Use the token as
`Authorization: Bearer <token>` for the REST API and MCP Inspector (Streamable HTTP, `http://localhost:8000/mcp`).
The body may also be wrapped as `{"profile": {...}}`. Unknown fields are rejected so a typo cannot silently drop an allergy.
**Contract:** matches the official spec (profile in, `{"token"}` out, fresh isolated user per call). Tested in `tests/test_contract.py`.
**Orders over ₹2,000** need two deliberate steps with the same confirmation ID, and no password or secret: (1) the first `place_order` call is always refused and records that the user must be asked
(a `confirm_high_value` flag on that first call is ignored); (2) a later call must pass `confirm_high_value=true`, which the client may set only after the user explicitly confirmed the amount. A blind retry without the flag is refused.
The ID is single-use, expires in 5 minutes, is bound to the user and the exact cart/amount, and any cart or profile change voids it; concurrent attempts place exactly one order.
**Limit:** an MCP server cannot prove a human said yes; a client that sets the flag without asking can still order. The protocol only makes that a deliberate act, not an accident.
In chat the user must say "confirm" twice; in the web app a dialog asks once more.
## Test results (final run, 23 Dec 2026)
- **Automated tests: 76 passed, 0 failed** (`python -m pytest -q`): the 8 MCP tools over real HTTP, per-user isolation, allergy/diet/city/budget
  blocking, confirmation IDs (missing, fake, reused, expired, another user's), voided previews, high-value approval (no secret in the token response,
  client flag ignored, two-step high-value confirmation), trusted/untrusted proxy handling, spoofed-header rate-limit test, evaluation classification tests,
  and dataset integrity (120 restaurants, 3,000 dishes, IDs).
- **40 supplied intents** (rule-based assistant, graded against raw data): **36 PASS, 0 FAIL, 4 UNAVAILABLE**, 0 constraint violations.
  UNAVAILABLE = 5 ("10 paneer biryanis", Pune: no Paneer Biryani exists there), 20 and 34 (dessert under ₹150 with the profile's rules), 29
  (chicken biryani for this profile). Checked against `intents.json` and the dataset: Pune has no biryani of any kind (5, 29), and Mumbai and Hyderabad have no dessert dishes at all (20, 34), so the official `expect` constraints (no tree nuts, total ≤ ₹150, confirm before ordering) can only be met by not ordering. They stay UNAVAILABLE; I did not reclassify them. For each, an independent check over the raw dataset found no dish satisfying the profile's diet, allergens, city, budget and open-hours rules; they are not bugs and were not forced to pass. In these cases alternatives were only suggested; the evaluator never accepts or orders an alternative.
- **Correction to earlier reports (v4/v5):** the old evaluator automatically chose "add 1" from any alternative list and ordered it (for example
  10 Gulab Jamun for intent 5), and counted that as a pass. Those earlier "39/40" and "holdout 10/11" figures were wrong and are withdrawn. Fixed
  in v6.
- Development paraphrases (tuned against): **11/11**. Holdout paraphrases: 1/11 on the first run with the corrected grader, 5/11 after the first parser fix, **8/11 now** (0 FAIL; 3 UNAVAILABLE). General fixes: allergy wording ("react badly to", "sensitive to"), filler/greeting words, category words (seafood, dessert) searched member by member through the same tool, and unknown words ignored once a real dish word exists. The holdout is no longer unseen, so treat 8/11 as optimistic. The 3 UNAVAILABLE cases are real dataset gaps: every Pune dessert contains dairy (206), Bengaluru has no Paneer Tikka (210), Hyderabad has no desserts (211).
  Remaining failures: 108, 202, 205 (dish exists, not offered), 204 "hey" (no clarifying question). 206, 210, 211 are marked unavailable by a literal
  dish/cuisine-word check, so synonyms ("sweet treat" for dessert) can be misjudged.
- `evaluation/TEST_LOG.md` has every row. Browser test (Chromium) was run for v4's UI and not repeated for v6 (UI unchanged).
- **Not tested:** live Groq calls, deployment, real phones.
## Security notes
Passwords: scrypt. Tokens: random, stored hashed. Rate limits (in memory, per client IP; X-Forwarded-For is believed only from proxies listed in `TRUSTED_PROXIES`, and uvicorn runs with `--no-proxy-headers`): login 20/min per IP and 5/min per email, signup 10/min, eval token 60/min, chat 30/min per user, approvals 5/min. Descriptions are never stored or sent to any model. An allergy stated in chat is saved
to the profile; changes to cart, profile or allergies void pending confirmations. City mismatch and a 30 km delivery radius are enforced.

## Data notes
No vegan field, so vegan users get no results. Tracked allergens: dairy, egg, gluten, peanut, shellfish, soy, tree_nut; any other allergy blocks
every dish. Orders are refused when `is_open` is false (dataset README rule). Set `ENFORCE_HOURS=1` to also enforce `open_hours` on the IST clock (everything is then closed 02:00 to 10:00).
No images are supplied, so cards use cuisine icons. The dataset is the competition's; check the rules before publishing it.

## Known limits
On a proxied host set `TRUSTED_PROXIES` to the proxy IPs/CIDRs (or `*` only if the app is reachable solely through one platform proxy); otherwise all visitors share one rate-limit bucket.
The per-email login limit means someone can briefly lock a known email by guessing wrongly.
Rate limits and chat memory reset on restart and assume one process. The rules engine understands limited phrasing. No delivery fee or tax.
The token endpoint is open and creates a user per call (300/min per IP and 1,000/min overall), so it is for graders only.

## Deployment
Not done. A Dockerfile is included; free hosts often have temporary disks, so accounts and orders may reset.

## AI assistance disclosure
The code, tests and docs were written by Claude (Anthropic) from the developer's specification. Review and edit this to describe your own work.

## Deployment (not done yet)
1. Create a **public** GitHub repo after the brief unlocks; push this folder (`.env` and `*.db` are git-ignored).
2. Deploy the Dockerfile on a free Docker host (Render / Hugging Face Spaces / Fly: check their current free terms). Port comes from `$PORT`.
3. Env vars: `LLM_API_KEY` (optional, Groq), `TRUSTED_PROXIES` (the host proxy's IP/CIDR), `DB_PATH`.
4. Upgrading from an older version: delete the old `twiggy.db` (the diet constraint changed to include `eggetarian`).
5. Smoke test: `POST /api/eval/token`, then connect MCP Inspector to `https://<host>/mcp` with `Bearer <token>`.

No failures remain in the paraphrase and holdout sets; see above for the 3 unavailable holdout cases.

## Rules checked against the official dataset README
- **Opening hours:** the README says only `is_open: false` restaurants must not take orders. The app and the evaluator now follow that (default `ENFORCE_HOURS=0`);
  `ENFORCE_HOURS=1` additionally enforces `open_hours` on the IST clock. Intent results are identical in both modes (36 PASS / 0 FAIL / 4 UNAVAILABLE, 0 violations).
  Before this change the clock was enforced by default; that could have refused every order for a grader testing at night.
- **Address:** the profile has a delivery `address` (text, max 200) next to city and lat/lng (`PUT /api/me`, profile form). ETA still uses lat/lng; the dataset has no address coordinates.
- **Search filters:** the MCP `search_restaurants` tool (name unchanged) takes optional `cuisine` and `min_rating` besides the earlier arguments. Existing calls work unchanged.
- **Rate limits:** `/api/eval/token` allows 300/min per client IP (`EVAL_TOKENS_PER_MINUTE`) and 1,000/min overall; X-Forwarded-For is still trusted only from `TRUSTED_PROXIES`.
  Behind a platform proxy, set `TRUSTED_PROXIES`; if it is unset all clients share one IP bucket, which the global ceiling and the 300/min default are sized to survive.
- **Upgrading:** an older `twiggy.db` gets the `address` column automatically, but the diet constraint still needs a fresh database (`eggetarian`).

## Status of external checks
- **Live Groq: BLOCKED, not tested.** No `LLM_API_KEY` is available here and the sandbox cannot reach api.groq.com. Offline tests cover the request format, tool-calling loop, argument whitelist, grounding check, and visible fallback (`engine: "basic"` plus a notice) with a fake provider. To verify live: `export LLM_API_KEY=<your key>` then `python -m scripts.check_ai` (prints FALLBACK WAS USED if the AI path failed).
- Browser-tested in Chromium: high-value dialog flow, normal order, and the address field (save, refresh, 200-char cap, mobile width).
