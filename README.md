
# Twiggy Genie

*Your food. Your rules. Your AI.*

A food-ordering agent whose safety rules are enforced in code, not in prompts.

## Project Status

- Uses the official competition dataset: **120 restaurants and 3,000 dishes**, with original IDs preserved. Dataset files were checked against the supplied originals.
- **Live application:** https://twiggy-genie-23nh.onrender.com
- Hosted on Render Free tier. Free services may sleep, and temporary storage may reset.
- The Groq AI integration is implemented but has **not been verified against the live Groq API**. The build environment could not reach `api.groq.com`, and no live API key was available during testing.
- Offline AI-path tests use a scripted stand-in model. They test integration plumbing and safety checks, not live AI responses.
- Without an API key, the application uses its rule-based assistant. All evaluation results below are for the rule-based assistant, not a live AI model.

## Features

- User signup and login.
- User profile with diet, allergies, budget, city, and optional delivery location.
- Restaurant browsing and filtering.
- Dish cards with Trust Receipts.
- Chat interface with visible tool traces.
- Cart with quantity controls and order preview.
- Single-use, five-minute order confirmation.
- Additional confirmation for orders above ₹2,000.
- Simulated order tracking: PLACED, ACCEPTED, PREPARING, OUT_FOR_DELIVERY, DELIVERED.
- Order cancellation.
- Eight MCP tools exposed at `/mcp`.
- Evaluation dashboard and `POST /api/eval/token` endpoint.

## Technology Stack

- Python 3.13
- FastAPI
- SQLite
- Official MCP SDK
- HTML, CSS, and JavaScript

The project uses free-tier services and open-source tools.

## Run Locally

Install dependencies:

```bash
pip install -r requirements.txt
```

Create your environment file:

```bash
cp .env.example .env
```

Adding `LLM_API_KEY` is optional. Without it, the rule-based assistant is used.

Start the application:

```bash
uvicorn app.main:app --no-proxy-headers --port 8000
```

Open http://localhost:8000.

Run automated tests:

```bash
python -m pytest -q
```

Run the evaluation:

```bash
python -m evaluation.run_eval
```

## Enabling the AI (Groq)

The project includes an optional Groq integration.

1. Create an API key through [Groq Console](https://console.groq.com/).
2. Add the key to your local `.env` file:

```env
LLM_API_KEY=your_key_here
```

3. Restart the application.
4. Check the AI integration with:

```bash
python -m scripts.check_ai
```

The default configured model is `openai/gpt-oss-120b`. The model can be changed using `LLM_MODEL`.

Groq free-tier limits may change. If the API is unavailable or a request fails, the application falls back to the rule-based assistant. The live Groq integration has not yet been independently verified.

## For Judges

The evaluation token endpoint is:

```http
POST /api/eval/token
```

Example request:

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

The endpoint returns exactly:

```json
{"token":"..."}
```

Supported diet values:

- `veg`
- `jain`
- `eggetarian`
- `nonveg`

Eggetarian allows vegetarian and egg dishes, but not meat. Egg allergen restrictions still apply.

The request body may also be wrapped as `{"profile": {...}}`. Unknown fields are rejected to prevent accidental omission of profile constraints.

Use the returned token as a bearer token for the REST API and MCP Inspector:

```http
Authorization: Bearer <token>
```

MCP endpoint:

```text
http://localhost:8000/mcp
```

The endpoint creates a fresh isolated user for each evaluation-token request. The contract is covered by `tests/test_contract.py`.

### High-Value Order Confirmation

Orders above ₹2,000 require two deliberate confirmation steps using the same confirmation ID.

1. The first `place_order` call is refused and records that the user must be asked. A `confirm_high_value` flag on this first call is ignored.
2. A later call must pass `confirm_high_value=true`, after the client has explicitly asked the user to confirm the amount.

The confirmation ID is single-use, expires after five minutes, and is bound to the user and exact cart and amount. Changes to the cart or profile invalidate the confirmation. Concurrent attempts can place only one order.

An MCP server cannot independently prove that a human said yes. The protocol makes the confirmation a deliberate client action rather than an accidental order.

In chat, the user must say "confirm" twice. In the web app, an additional confirmation dialog is displayed.

## Test Results

**Final reported automated test run: 23 December 2026**

- **76 passed, 0 failed** using `python -m pytest -q`.
- Tests cover all eight MCP tools over real HTTP, per-user isolation, allergy and diet restrictions, city and budget checks, confirmation IDs, high-value approval, proxy handling, rate limiting, evaluation classification, and dataset integrity.

### Official Intent Evaluation

Results for the 40 supplied intents using the rule-based assistant:

| Result | Count |
|---|---:|
| PASS | 36 |
| FAIL | 0 |
| UNAVAILABLE | 4 |
| Constraint violations | 0 |

The four unavailable intents are 5, 20, 29, and 34. Independent checks against the raw dataset found no dish satisfying the relevant profile, allergen, city, budget, and opening-hours constraints.

These cases remain UNAVAILABLE rather than being forced into a PASS by suggesting or ordering an alternative.

### Evaluation Corrections

Earlier v4/v5 reports of 39/40 and holdout 10/11 were withdrawn. The earlier evaluator could automatically choose an alternative and count it as a successful order. This was corrected in v6.

### Paraphrase Evaluation

- Development paraphrases: 11/11.
- Holdout paraphrases: 8/11 on the latest reported run.
- The holdout set was used during development, so 8/11 should be treated as an optimistic result, not as an independent final benchmark.
- Three holdout cases were marked unavailable because of dataset gaps.

Detailed results are available in `evaluation/TEST_LOG.md`.

### Manual Testing

- Chromium testing covered the high-value confirmation dialog, normal order flow, and address field.
- The browser test was originally run against v4 and was not repeated for v6 because the UI was unchanged.
- Real-phone compatibility has not been verified.

## Security Notes

- Passwords are hashed using scrypt.
- Authentication tokens are random and stored hashed.
- Rate limits are applied per client IP or user, depending on the endpoint.
- `X-Forwarded-For` is trusted only from configured `TRUSTED_PROXIES`.
- Uvicorn is run with `--no-proxy-headers`.
- Descriptions are not stored or sent to an AI model.
- Allergies stated in chat are saved to the user's profile.
- Cart, profile, and allergy changes invalidate pending confirmations.
- City mismatch and a 30 km delivery radius are enforced.

Configured limits include login, signup, evaluation-token, chat, and approval rate limits. The evaluation-token endpoint allows 300 requests per minute per client IP and 1,000 requests per minute overall.

## Data Notes

- The dataset does not contain a vegan field, so vegan users receive no matching results.
- Tracked allergens: dairy, egg, gluten, peanut, shellfish, soy, and tree nuts.
- Any unsupported allergy blocks every dish.
- Orders are refused when `is_open` is false, following the dataset README rule.
- Setting `ENFORCE_HOURS=1` additionally enforces `open_hours` using the IST clock. Under this setting, everything is closed between 02:00 and 10:00.
- No restaurant images are supplied, so cuisine icons are used.
- The dataset belongs to the competition. Check the competition rules before redistributing it.

## Known Limitations

- The rule-based assistant supports limited phrasing and may not understand every natural-language request.
- The token endpoint is intended for graders and creates a fresh user per call.
- Rate limits and chat memory are in-memory and reset on restart. They assume a single application process.
- The application does not calculate delivery fees or taxes.
- On a proxied host, configure `TRUSTED_PROXIES` with the proxy IPs or CIDRs. Use `*` only when the app is reachable solely through one trusted platform proxy.
- The per-email login limit may temporarily lock a known email after repeated incorrect attempts.
- Render Free tier storage and service availability are not guaranteed to be persistent.

## Deployment

The application is deployed on Render:

https://twiggy-genie-23nh.onrender.com

The deployed application was smoke-tested. Because it uses the Render Free tier, the service may sleep and its temporary database storage may reset after restarts or redeployments.

The included `Dockerfile` can also be used for other compatible hosting environments.

## AI Assistance Disclosure

AI tools, including Claude (Anthropic) and ChatGPT, assisted during development with code generation, debugging, documentation, and review. The developer provided the project requirements, reviewed the implementation, ran tests, evaluated results, and is responsible for the final submitted project.

## Rules Checked Against the Official Dataset README

- **Opening hours:** The application follows the rule that restaurants with `is_open: false` must not accept orders. `ENFORCE_HOURS=0` is the default. Setting it to `1` additionally enforces `open_hours` using the IST clock.
- **Address:** The user profile supports a delivery address (maximum 200 characters), city, and latitude/longitude. ETA calculations use latitude and longitude because the dataset does not provide address coordinates.
- **Search filters:** The `search_restaurants` MCP tool supports optional `cuisine` and `min_rating` filters in addition to its earlier arguments.
- **Rate limits:** The evaluation-token endpoint allows 300 requests per minute per client IP and 1,000 requests per minute overall. Forwarded IPs are trusted only when configured through `TRUSTED_PROXIES`.
- **Database upgrades:** Older databases receive the address column automatically. A fresh database is required for the updated `eggetarian` diet constraint.

## Status of External Checks

- **Live Groq API:** Not tested. No live API key was available during the build verification.
- **Offline AI tests:** A scripted provider checks request formatting, tool-calling flow, argument validation, grounding checks, and fallback behavior.
- **Deployment:** Smoke-tested on Render Free tier.
- **Browser:** Chromium testing covered the high-value confirmation dialog, normal order, and address field.
- **Real-phone compatibility:** Not verified.

---

**Twiggy Genie — Your food. Your rules. Your AI.**
