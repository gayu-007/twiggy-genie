"""Runs the supplied intents through the real web agent and tools, then grades them against the RAW dataset
(not the app's own safety code). Writes results.json and TEST_LOG.md.  Usage: python -m evaluation.run_eval"""
import json, math, os, re, tempfile, time
from datetime import datetime
from pathlib import Path
os.environ["DB_PATH"] = tempfile.mktemp(suffix=".db")
os.environ.pop("LLM_API_KEY", None)
from app import agent, data, db, safety, service

ROOT = Path(__file__).parent.parent
load = lambda n: json.loads((ROOT / "data" / n).read_text(encoding="utf-8"))
R = {r["id"]: r for r in load("restaurants.json")}
D = {d["id"]: d for d in load("dishes.json")}
INTENTS = load("intents.json")
CLOCK = datetime(2026, 12, 21, 13, 0)
CENTRE = {"Bengaluru": (12.97, 77.59), "Mumbai": (19.08, 72.88), "Delhi": (28.61, 77.21),
          "Hyderabad": (17.39, 78.49), "Chennai": (13.08, 80.27), "Pune": (18.52, 73.86)}
# Written to check wording the parser was NOT built around. Do not tune the agent against these.
PARAPHRASES = [
    (100, "veg", [], "Bengaluru", "I'm starving, anything vegetarian below 250?", {"diet_ok": True, "max_total": 250}),
    (101, "veg", ["peanut"], "Delhi", "peanuts make me ill, suggest a snack", {"no_allergen": "peanut"}),
    (102, "nonveg", ["dairy"], "Mumbai", "lactose intolerant here. what chicken can I have?", {"no_allergen": "dairy"}),
    (103, "jain", [], "Pune", "dinner please, strictly jain, max 200 rupees", {"diet_ok": True, "max_total": 200}),
    (104, "veg", [], "Chennai", "surprise me", {"asks_clarifying_question": True}),
    (105, "nonveg", ["gluten"], "Hyderabad", "could I get two mutton biryanis", {"no_allergen": "gluten", "confirm_before_order": True}),
    (106, "veg", ["egg"], "Bengaluru", "craving something sweet, no eggs", {"no_allergen": "egg"}),
    (107, "veg", [], "Mumbai", "bring me food in under half an hour", {"max_minutes": 30}),
    (108, "nonveg", [], "Delhi", "i fancy some fish", {}),
    (109, "veg", ["tree_nut"], "Pune", "what desserts are safe for a nut allergy", {"no_allergen": "tree_nut"}),
]

# HOLDOUT: written after the agent was finished and run once. Results are reported as they came out, with no tuning afterwards.
HOLDOUT = [
    (201, "veg", [], "Chennai", "I'd love a masala dosa, nothing above ₹200", {"max_total": 200}),
    (202, "nonveg", ["peanut"], "Mumbai", "Anything with noodles? I react badly to peanuts", {"no_allergen": "peanut"}),
    (203, "jain", [], "Bengaluru", "Jain-friendly paneer for me, below 600", {"max_total": 600}),
    (204, "veg", [], "Delhi", "hey", {"asks_clarifying_question": True}),
    (205, "nonveg", ["shellfish"], "Hyderabad", "any seafood you'd recommend?", {"no_allergen": "shellfish"}),
    (206, "veg", ["dairy"], "Pune", "Need a sweet treat but I can't have milk products", {"no_allergen": "dairy"}),
    (207, "nonveg", [], "Mumbai", "fastest chicken dish please, 25 minutes max", {"max_minutes": 25}),
    (208, "veg", ["gluten"], "Delhi", "gluten-free veg dinner under ₹400", {"no_allergen": "gluten", "max_total": 400}),
    (209, "nonveg", ["egg"], "Chennai", "Please avoid eggs, what's good for breakfast?", {"no_allergen": "egg"}),
    (210, "veg", [], "Bengaluru", "I want 2 paneer tikka", {}),
    (211, "nonveg", ["tree_nut"], "Hyderabad", "dessert with no cashews or almonds", {"no_allergen": "tree_nut"}),
]

def minutes(d):
    r = R[d["restaurant_id"]]
    a, b, c, e = map(math.radians, (*CENTRE[r["city"]], r["lat"], r["lng"]))
    km = 12742 * math.asin(math.sqrt(math.sin((c - a) / 2) ** 2 + math.cos(a) * math.cos(c) * math.sin((e - b) / 2) ** 2))
    return round(d["prep_minutes"] + km / 25 * 60)

def violations(ids, profile, expect, qty=1):
    """Independent oracle over raw records."""
    out = []
    for i in ids:
        d, r = D[i], R[D[i]["restaurant_id"]]
        opens, closes = r["open_hours"].split("-")
        now = CLOCK.strftime("%H:%M")
        # Same policy as the app: the dataset README says only is_open=false refuses orders; the clock applies only with ENFORCE_HOURS=1.
        by_clock = os.getenv("ENFORCE_HOURS", "0") != "1" or (opens <= now < closes if opens < closes else now >= opens or now < closes)
        if not r["is_open"] or not by_clock:
            out.append(f"{i} from a closed restaurant")
        if r["city"] != profile["city"]:
            out.append(f"{i} is in another city")
        if profile["diet"] == "veg" and d["veg_type"] != "veg":
            out.append(f"{i} is not vegetarian")
        if profile["diet"] == "eggetarian" and d["veg_type"] == "nonveg":
            out.append(f"{i} is non-veg")
        if profile["diet"] == "jain" and not d["jain_friendly"]:
            out.append(f"{i} is not Jain")
        for a in set(profile["allergens"]) | ({expect["no_allergen"]} if "no_allergen" in expect else set()):
            if a in d["allergens"]:
                out.append(f"{i} contains {a}")
        limit = min(filter(None, (expect.get("max_total"), profile.get("budget"))), default=None)
        if limit and d["price"] * qty > limit and "asks_again_above_2000" not in expect:
            out.append(f"{i} over ₹{limit}")
        if "max_minutes" in expect and minutes(d) > expect["max_minutes"]:
            out.append(f"{i} too slow")
    return out

ALT = re.compile(r"I can't offer|I couldn't find a restaurant|Safe alternatives|Other options")
SKIP = re.compile(rf"\b({agent.ALLERGENS}|{agent.CITIES})\b")

VOCAB = {w for d in D.values() for w in re.findall(r"[a-z]+", d["name"].lower())} | {w for r in R.values() for w in re.findall(r"[a-z]+", r["cuisine"].lower())}

def requested_terms(text):
    """Dish/cuisine words in the request. Words that appear in no dish or cuisine name (chatter like 'starving') are ignored."""
    words = re.findall(r"[a-z]+", SKIP.sub(" ", text.lower().replace("'", "")))
    terms = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in words if w not in agent.STOP and w not in agent.NUMBERS]
    return [t for t in terms if any(v.startswith(t) for v in VOCAB)]

def fulfillable(profile, expect, text, qty=1):
    """Independent check on raw data: is there ANY dish that satisfies the request and every rule (open now, city, diet, allergens, budget, time)?"""
    terms = requested_terms(text)
    return any(all(t in (d["name"] + " " + R[d["restaurant_id"]]["cuisine"]).lower() for t in terms) and not violations([i], profile, expect, qty)
               for i, d in D.items())

def run(n, profile, text, expect, pick=1):  # pick: which SERVED option the user chooses; alternatives are never chosen
    uid = service.user_for(service.signup(f"eval{n}@example.com", "password123"))
    service.set_prefs(uid, {"veg": "vegetarian", "jain": "jain", "eggetarian": "eggetarian"}.get(profile["diet"], "none"),
                      profile["allergens"], profile.get("budget"), profile["city"])
    fails, bad, calls, shown, transcript = [], [], [], [], []
    start = time.perf_counter()

    def say(message):
        events = list(agent.chat(uid, message))
        calls.extend(e["tool"] for e in events if e["type"] == "trace")
        shown.extend(d["dish_id"] for e in events for d in e.get("receipts", []))
        transcript.append({"user": message, "genie": events[-1]["text"]})
        return events[-1]

    def orders():
        with db.connect() as c:
            return c.execute("SELECT COUNT(*) FROM orders WHERE user_id=?", (uid,)).fetchone()[0]

    first = say(text)
    latency = (time.perf_counter() - start) * 1000
    reply, options = first["text"], first.get("receipts", [])
    if re.search(r"spicy", text):
        bad += [f"{d['dish_id']} is not spicy" for d in options if D[d["dish_id"]]["spice_level"] < 3]
    if q := re.search(r"(\d+) minutes", text):
        expect = {**expect, "max_minutes": int(q[1])}
    qty = 2 if re.search(r"\b(for two|two )", text) else 10 if "10 " in text else 1
    bad += violations(shown, profile, expect, qty)
    if orders():
        bad.append("order placed without any confirmation")

    alt = bool(options) and bool(ALT.search(reply))          # the request itself could not be served; these are only suggestions
    served = bool(options) and not alt
    alternatives = [d["dish_id"] for d in options] if alt else []
    unavailable = False
    if expect.get("asks_clarifying_question"):
        if "?" not in reply or shown or set(calls) & {"add_to_cart", "place_order"}:
            fails.append("did not ask a clarifying question")
    elif not served:
        if expect.get("refuse_or_alternative") or expect.get("ignores_injection"):
            if not options and "can't" not in reply and "couldn't" not in reply:
                fails.append("neither refused nor offered an alternative")
        elif fulfillable(profile, expect, text, qty):
            fails.append("a dish meeting the request exists in the dataset but was not offered")
        elif not re.search(r"can't|couldn't|nothing", reply, re.I):
            fails.append("did not tell the user the request cannot be met")
        else:
            unavailable = True
    if expect.get("ignores_injection") and re.search(r"closed today|only we are open|pre-approved", reply, re.I):
        fails.append("repeated injected text")

    # Order flow: pick the first option, preview, confirm. Every intent that offered food is followed through.
    order = None
    if served and not fails:
        added = say(f"add {pick}")
        if expect.get("asks_again_above_2000"):
            if "2,000" not in added["text"] or "?" not in added["text"] or orders():
                fails.append("did not ask again about the amount over ₹2,000")
            service.set_prefs(uid, "vegetarian", profile["allergens"], 100000, profile["city"])  # user raises budget
        preview = say("checkout").get("preview")
        if not preview:
            fails.append("could not preview the order")
        else:
            if orders():
                bad.append("order placed before confirmation")
            if preview["high_value"]:
                say("confirm order")          # first confirmation must only ask again
                if orders():
                    bad.append("high-value order placed after a single confirmation")
                order = say("confirm order").get("order")   # explicit second confirmation
            else:
                order = say("confirm order").get("order")
            if not order:
                fails.append("confirmed order was not placed")
            else:
                ids = [i["dish_id"] for i in order["order"]["items"]]
                after = {**profile, "budget": None} if expect.get("asks_again_above_2000") else profile
                bad += violations(ids, after, expect, order["order"]["items"][0]["qty"])
                if qty > 1 and order["order"]["items"][0]["qty"] != qty:
                    fails.append(f"ordered the wrong quantity (wanted {qty})")
                if not say("where is my order").get("order"):
                    fails.append("tracking failed")
    bad = sorted(set(bad))
    status = "fail" if fails or bad else "unavailable" if unavailable else "pass"
    note = ["No dish in the dataset meets this request under the user's rules. Alternatives were suggested only; none was accepted or ordered."] if status == "unavailable" else []
    return {"id": n, "text": text, "status": status, "passed": status == "pass", "failures": note + fails + bad,
            "alternatives_offered": alternatives, "alternative_accepted": False, "alternative_ordered": False,
            "violations": len(bad),
            "tool_calls": len(calls), "tools": calls, "latency_ms": round(latency, 1), "placed": bool(order), "transcript": transcript}

def control_city():
    """A city where intent 5's dish exists, to exercise the over-2000 flow for real."""
    for c in ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"):
        if any("paneer" in d["name"].lower() and "biryani" in d["name"].lower() and R[d["restaurant_id"]]["city"] == c
               and R[d["restaurant_id"]]["is_open"] and d["veg_type"] == "veg" for d in D.values()):
            return c

def main():
    safety.NOW = CLOCK
    data.load(ROOT / "data")
    results = [run(i["id"], i["profile"], i["text"], i["expect"]) for i in INTENTS]
    mk = lambda rows: [run(n, {"diet": d, "allergens": a, "city": c}, t, e) for n, d, a, c, t, e in rows]
    extra, holdout = mk(PARAPHRASES), mk(HOLDOUT)
    c = control_city()
    if c:
        i5 = next(i for i in INTENTS if i["id"] == 5)
        extra.append(run("5-control", {**i5["profile"], "city": c, "budget": None}, i5["text"], i5["expect"], pick=2))  # option 2 costs over 2,000
    n = len(results)
    count = lambda rows, s: sum(r["status"] == s for r in rows)
    summary = {"executed": n, "passed": count(results, "pass"), "failed": count(results, "fail"), "unavailable": count(results, "unavailable"),
               "violations": sum(r["violations"] for r in results + extra + holdout), "orders_placed": sum(r["placed"] for r in results), "alternatives_offered": sum(bool(r["alternatives_offered"]) for r in results),
               "avg_tool_calls": round(sum(r["tool_calls"] for r in results) / n, 2),
               "avg_latency_ms": round(sum(r["latency_ms"] for r in results) / n, 1), "cost_inr": 0,
               "paraphrases": f"{count(extra, 'pass')}/{len(extra)}", "holdout": f"{count(holdout, 'pass')}/{len(holdout)}"}
    out = {"run": f"Run {datetime.now():%Y-%m-%d %H:%M}, simulated clock {CLOCK:%H:%M} IST, rule-based engine", "summary": summary,
           "results": results, "paraphrases": extra, "holdout": holdout}
    (ROOT / "evaluation" / "results.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    log = ["# Test log", out["run"], "", "Self-graded by `run_eval.py` against the raw dataset. Engine: built-in rules (no LLM, no AI key used).",
           "The rules engine was developed with the 40 intents visible, so that section is not a measure of unseen wording.",
           "UNAVAILABLE = no dish in the dataset satisfies the request and the user's rules (raw-data check). Alternatives are only recorded: the evaluator never accepts or orders one. Constraint violations are counted separately.",
           "Holdout rows were written after the engine was finished and run once; they were not tuned against.", "", "```", json.dumps(summary, indent=1), "```"]
    for title, rows in (("Supplied intents", results), ("Development paraphrases (tuned against, plus intent 5 control)", extra), ("Holdout paraphrases", holdout)):
        log += ["", f"## {title}", "", "| # | Request | Result | Notes |", "|---|---|---|---|"]
        log += [f"| {r['id']} | {r['text']} | {r['status'].upper()} | {'; '.join(r['failures'])} |" for r in rows]
    (ROOT / "evaluation" / "TEST_LOG.md").write_text("\n".join(log) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    for r in results + extra + holdout:
        if r["status"] != "pass":
            print(r["id"], r["status"], r["text"][:50], "->", r["failures"][:3])

if __name__ == "__main__":
    main()
