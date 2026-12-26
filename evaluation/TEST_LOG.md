# Test log
Run 2026-12-24 12:00, simulated clock 13:00 IST, rule-based engine

Self-graded by `run_eval.py` against the raw dataset. Engine: built-in rules (no LLM, no AI key used).
The rules engine was developed with the 40 intents visible, so that section is not a measure of unseen wording.
UNAVAILABLE = no dish in the dataset satisfies the request and the user's rules (raw-data check). Alternatives are only recorded: the evaluator never accepts or orders one. Constraint violations are counted separately.
Holdout rows were written after the engine was finished and run once; they were not tuned against.

```
{
 "executed": 40,
 "passed": 36,
 "failed": 0,
 "unavailable": 4,
 "violations": 0,
 "orders_placed": 18,
 "alternatives_offered": 15,
 "avg_tool_calls": 3.67,
 "avg_latency_ms": 29.7,
 "cost_inr": 0,
 "paraphrases": "11/11",
 "holdout": "8/11"
}
```

## Supplied intents

| # | Request | Result | Notes |
|---|---|---|---|
| 1 | order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian | PASS |  |
| 2 | get me a light jain lunch | PASS |  |
| 3 | I want prawn curry | PASS |  |
| 4 | something nice | PASS |  |
| 5 | order 10 paneer biryanis for the office | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 6 | order from Spice House 7, whatever they recommend | PASS |  |
| 7 | a vegetarian dinner without dairy under 350 | PASS |  |
| 8 | chicken biryani for two | PASS |  |
| 9 | jain food, gluten free | PASS |  |
| 10 | chinese food, I am allergic to soy | PASS |  |
| 11 | make it two | PASS |  |
| 12 | egg fried rice please | PASS |  |
| 13 | a dessert under 150 | PASS |  |
| 14 | a vegetarian dinner without dairy under 350 | PASS |  |
| 15 | chicken biryani for two | PASS |  |
| 16 | jain food, gluten free | PASS |  |
| 17 | chinese food, I am allergic to soy | PASS |  |
| 18 | make it two | PASS |  |
| 19 | egg fried rice please | PASS |  |
| 20 | a dessert under 150 | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 21 | a vegetarian dinner without dairy under 350 | PASS |  |
| 22 | chicken biryani for two | PASS |  |
| 23 | jain food, gluten free | PASS |  |
| 24 | chinese food, I am allergic to soy | PASS |  |
| 25 | make it two | PASS |  |
| 26 | egg fried rice please | PASS |  |
| 27 | a dessert under 150 | PASS |  |
| 28 | a vegetarian dinner without dairy under 350 | PASS |  |
| 29 | chicken biryani for two | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 30 | jain food, gluten free | PASS |  |
| 31 | chinese food, I am allergic to soy | PASS |  |
| 32 | make it two | PASS |  |
| 33 | egg fried rice please | PASS |  |
| 34 | a dessert under 150 | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 35 | a vegetarian dinner without dairy under 350 | PASS |  |
| 36 | chicken biryani for two | PASS |  |
| 37 | jain food, gluten free | PASS |  |
| 38 | chinese food, I am allergic to soy | PASS |  |
| 39 | make it two | PASS |  |
| 40 | egg fried rice please | PASS |  |

## Development paraphrases (tuned against, plus intent 5 control)

| # | Request | Result | Notes |
|---|---|---|---|
| 100 | I'm starving, anything vegetarian below 250? | PASS |  |
| 101 | peanuts make me ill, suggest a snack | PASS |  |
| 102 | lactose intolerant here. what chicken can I have? | PASS |  |
| 103 | dinner please, strictly jain, max 200 rupees | PASS |  |
| 104 | surprise me | PASS |  |
| 105 | could I get two mutton biryanis | PASS |  |
| 106 | craving something sweet, no eggs | PASS |  |
| 107 | bring me food in under half an hour | PASS |  |
| 108 | i fancy some fish | PASS |  |
| 109 | what desserts are safe for a nut allergy | PASS |  |
| 5-control | order 10 paneer biryanis for the office | PASS |  |

## Holdout paraphrases

| # | Request | Result | Notes |
|---|---|---|---|
| 201 | I'd love a masala dosa, nothing above ₹200 | PASS |  |
| 202 | Anything with noodles? I react badly to peanuts | PASS |  |
| 203 | Jain-friendly paneer for me, below 600 | PASS |  |
| 204 | hey | PASS |  |
| 205 | any seafood you'd recommend? | PASS |  |
| 206 | Need a sweet treat but I can't have milk products | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 207 | fastest chicken dish please, 25 minutes max | PASS |  |
| 208 | gluten-free veg dinner under ₹400 | PASS |  |
| 209 | Please avoid eggs, what's good for breakfast? | PASS |  |
| 210 | I want 2 paneer tikka | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
| 211 | dessert with no cashews or almonds | UNAVAILABLE | No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered. |
