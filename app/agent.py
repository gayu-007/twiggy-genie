"""Chat entry point. Safety statements and order confirmations are handled here by code. Everything else goes to
the AI agent (ai.py) when LLM_API_KEY is set, with this rule-based parser as the fallback."""
import json, os, re
import httpx
from . import ai, db, service
from .data import expand

SESSIONS = {}  # per user, in memory
NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
NUM = r"\d+|" + "|".join(NUMBERS)
CATEGORIES = {"seafood": ["fish", "prawn", "crab"], "dessert": ["gulab", "rasmalai", "brownie", "custard"], "sweet": ["gulab", "rasmalai", "brownie", "custard"]}  # words that name a group of dishes
ALLERGENS = r"peanuts?|tree[ _]?nuts?|nuts?|cashews?|almonds?|dairy|milk|lactose|gluten|wheat|soya?|eggs?|shellfish|prawns?|fish|sesame|mustard"
CITIES = r"bengaluru|bangalore|mumbai|delhi|hyderabad|chennai|pune|kolkata|ahmedabad|jaipur"
STOP = set("""id ill ive let lets i i'm im a an the am is are be me my we us our you your it its they them this that these those some any to of on at in
for from with without and or no not please pls can could would like want wants need get got give find show have having order add
recommend suggest whatever something anything nice good tasty great best food foods dish dishes restaurant restaurants meal
lunch dinner breakfast snack eat hungry light office people person under below within less than rs inr rupees budget cheap cheaper
arrives arrive arriving delivery delivered deliver minutes mins min allergic allergy allergies free avoid spicy hot mild option
options surprise bring max maximum upto most half hour rupees bucks strictly vegetarian veg non vegan jain today tonight now quick quickly fast hey hi hello hiya there namaste thanks thank react badly fancy craving feel feeling little bit really very just also maybe""".split())

def session(uid):
    return SESSIONS.setdefault(uid, {"shown": [], "last": None, "preview": None, "search": {}, "avoid": set(), "want_qty": 1})

def run_tool(uid, s, name, args):
    """Execute one real backend tool and yield a visible trace."""
    if name in ("search_restaurants", "add_to_cart", "preview_order"):
        args = {**args, "avoid_allergens": sorted(s["avoid"] | set(args.get("avoid_allergens", [])))}
    try:
        result, ok = getattr(service, name)(uid, **args), True
    except (service.Refused, TypeError, ValueError) as e:
        result, ok = {"error": str(e)}, False
    yield {"type": "trace", "tool": name, "args": args, "ok": ok, "result": result}
    return result

def say(text, **extra):
    return {"type": "reply", "text": text, **extra}

def present(s, result, intro, dishes=None):
    if dishes is None:
        dishes = [d for r in result["restaurants"] for d in r["dishes"][:2]][:5]
    if not dishes:
        return say("Nothing open matches all of your rules. Shall I try a different dish, budget or delivery time? I won't relax allergy or diet rules.")
    s["shown"], s["last"] = dishes, dishes[0]["dish_id"]
    q = s["want_qty"]
    lines = "\n".join(f"{i}. {d['dish']}, ₹{d['price']:g}{f' (×{q} = ₹{d_total:g})' if q > 1 else ''} from {d['restaurant']}"
                      for i, d in enumerate(dishes, 1) for d_total in [round(d["price"] * q, 2)])
    return say(f"{intro}\n{lines}\nWhich one? Say 'add 1' to pick.", receipts=dishes)

_VOCAB = {}

def vocabulary():
    """Every word in dish names, cuisines and restaurant names (cached per database)."""
    if db.path() not in _VOCAB:
        with db.connect() as c:
            rows = [json.loads(r["data"]) for r in c.execute("SELECT data FROM dishes")] + [json.loads(r["data"]) for r in c.execute("SELECT data FROM restaurants")]
        _VOCAB[db.path()] = {w for d in rows for w in re.findall(r"[a-z]+", f"{d['name']} {d.get('cuisine', '')}".lower())}
    return _VOCAB[db.path()]

def restaurant_named(message):
    """(id, name) of a restaurant mentioned by name. Names only, never descriptions."""
    with db.connect() as c:
        rows = c.execute("SELECT id, data FROM restaurants").fetchall()
    hits = [(r["id"], json.loads(r["data"])["name"]) for r in rows]
    hits = [h for h in hits if re.search(rf"\b{re.escape(h[1].lower())}\b", message)]
    return max(hits, key=lambda h: len(h[1]), default=None)

def search(uid, s, m, found):
    """Turn a request into real tool calls and safe suggestions."""
    args = {}
    if q := re.search(r"(?:under|below|budget(?: of)?|less than|within|max(?:imum)?|up ?to|at most)\s*(?:of )?(?:₹|rs\.?|inr)?\s*(\d+)(?!\d|\s*min)|(?:₹|\brs\.? ?)(\d+)|(\d+)\s*(?:rupees|bucks)", m):
        args["max_price"] = float(next(g for g in q.groups() if g))
    if q := re.search(r"(\d+)\s*min", m):
        args["max_delivery_minutes"] = int(q[1])
    elif q := re.search(r"\b(half an|an|one) hour\b", m):
        args["max_delivery_minutes"] = 30 if q[1] == "half an" else 60
    if q := re.search(r"\b(jain|vegan|vegetarian|eggetarian|veg)\b", re.sub(r"non[- ]?veg\w*", "", m)):
        args["diet"] = "vegetarian" if q[1] == "veg" else q[1]
    if q := re.search(rf"\b({CITIES})\b", m):
        args["city"] = "bengaluru" if q[1] == "bangalore" else q[1]
    if re.search(r"\b(mild|less spicy|not spicy)\b", m):
        args["max_spice"] = 2
    elif re.search(r"\b(spicy|hot)\b", m):
        args["min_spice"] = 3
    qty = re.search(rf"\bfor ({NUM})\b(?!\s*min)|\b(?:order|add|get|want)\s+({NUM})\s+(?=[a-z])", m)
    s["want_qty"] = 1
    if qty:
        word = qty[1] or qty[2]
        s["want_qty"] = max(1, min(NUMBERS.get(word) or int(word), 20))
        if "max_price" in args:  # "under 500 for two" is a total
            args["max_price"] = args["max_price"] / s["want_qty"]

    named = restaurant_named(m)
    unknown = not named and re.search(r"\bfrom ([a-z][a-z' ]*? \d+)\b", m)
    text = m.replace(named[1].lower(), " ") if named else m.replace(unknown[0], " ") if unknown else m
    text = re.sub(rf"\b({CITIES})\b", " ", text.replace("'", ""))
    if found:
        text = re.sub(rf"\b({ALLERGENS})\b", " ", text)
    terms = [w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z]+", text)
             if w not in STOP and w not in NUMBERS]

    chatter = []
    known = lambda t: t in CATEGORIES or any(v.startswith(t) for v in vocabulary())
    if args or found or any(known(t) for t in terms):  # a real constraint or dish word exists, so unknown words are filler ("starving"); say so rather than hide it
        chatter = [t for t in terms if not known(t)]
        terms = [t for t in terms if t not in chatter]
    if named:
        menu = yield from run_tool(uid, s, "get_menu", {"restaurant_id": named[0]})
        prefs = service.get_prefs(uid)
        safe = [d for d in menu.get("dishes", []) if d["safe"] and not (set(d["problems"]))
                and d["within_budget"] is not False and all(t in d["dish"].lower() for t in terms)]
        if s["avoid"] - set(prefs["allergens"]):  # allergies said in chat but not saved
            r = yield from run_tool(uid, s, "search_restaurants", {"query": named[1], "city": args.get("city"), "limit": 20})
            allowed = {d["dish_id"] for x in r.get("restaurants", []) for d in x["dishes"]}
            safe = [d for d in safe if d["dish_id"] in allowed]
        if not menu.get("open"):
            yield say(f"{named[1]} is closed right now, so it can't take orders. Shall I look elsewhere?")
            return
        safe.sort(key=lambda d: -(d["rating"] or 0))
        yield present(s, menu, f"Top-rated dishes at {named[1]} that pass your rules:", safe[:5])
        return

    if not terms and not args and not found and not unknown:
        yield say("What are you in the mood for? A dish, cuisine, budget or delivery time all help.")
        return
    args["query"] = " ".join(terms)
    s["search"] = args
    group = next((t for t in terms if t in CATEGORIES), None)
    if group:  # "seafood", "dessert": search each member dish and merge, still through the same tool and safety rules
        rest, merged = [t for t in terms if t != group], {}
        for member in CATEGORIES[group]:
            part = yield from run_tool(uid, s, "search_restaurants", {**args, "query": " ".join(rest + [member])})
            if "error" in part:
                r = part
                break
            for x in part["restaurants"]:
                if x["restaurant_id"] in merged:
                    merged[x["restaurant_id"]]["dishes"] += x["dishes"]
                else:
                    merged[x["restaurant_id"]] = x
            r = part
        else:
            r = {**r, "restaurants": sorted(merged.values(), key=lambda x: -(x["rating"] or 0))[:5]}
    else:
        r = yield from run_tool(uid, s, "search_restaurants", args)
    note = f"I couldn't find a restaurant called '{unknown[1].title()}', so I haven't ordered anything. " if unknown else ""
    note = (f"I ignored '{' '.join(chatter)}' because it matches no dish. " if chatter else "") + note
    if "error" in r:
        yield say(r["error"])
    elif r["restaurants"] or not terms:
        yield present(s, r, note + ("Other options that pass your rules:" if unknown else "These pass your rules:"))
    else:
        for fallback in (terms[1:], terms[-1:], []):
            r = yield from run_tool(uid, s, "search_restaurants", {**args, "query": " ".join(fallback)})
            if r.get("restaurants"):
                break
        rules_text = ", ".join(filter(None, [r["applied"]["diet"] if r["applied"]["diet"] != "none" else "",
                                             "no " + "/".join(r["applied"]["avoid"]) if r["applied"]["avoid"] else ""]))
        why = f" with your rules ({rules_text})" if rules_text else " right now"
        yield present(s, r, note + f"I can't offer '{' '.join(terms)}'{why}. Safe alternatives:")

def stated_allergens(m):
    trigger = r"allerg|intoleran|react|sensitiv|without|\bno |free|avoid|can'?t (eat|have)|cannot (eat|have)|makes? me (ill|sick)"
    found = re.findall(rf"\b({ALLERGENS})\b", m) if re.search(trigger, m) else []
    return [a.rstrip("s") if a.rstrip("s") in ("peanut", "egg", "nut", "tree nut", "cashew", "almond", "prawn") else a for a in found]

def rules(uid, s, message):
    m = message.lower().replace("’", "'").strip(" .!?")
    found = stated_allergens(m)
    add = re.match(rf"(?:add|order|i'?ll take)\s+(?:({NUM})\s+(?:of\s+)?)?(?:(?:number\s+|#)?(\d+)|(.+))$", m)
    pick = None
    if add:
        word, index, name = add[1], add[2], (add[3] or "").strip()
        if index:
            pick = [s["shown"][int(index) - 1]] if 0 < int(index) <= len(s["shown"]) else []
        else:
            pick = [d for d in s["shown"] if name in d["dish"].lower()] or None

    if q := re.match(r"(?:remove|delete|cancel)\s+(?:the\s+)?(?!(?:my\s+|the\s+)?order\b|it$)(.+)$", m):
        cart = yield from run_tool(uid, s, "view_cart", {})
        hits = [i for i in cart["items"] if q[1].replace(" dish", "") in i["name"].lower()]
        if len(hits) != 1:
            yield say("Which dish in your cart should I remove?" if cart["items"] else "Your cart is empty.")
            return
        yield from run_tool(uid, s, "add_to_cart", {"dish_id": hits[0]["dish_id"], "quantity": 0})
        s["preview"] = None
        yield say(f"Removed {hits[0]['name']}.")
    elif re.fullmatch(r"(please )?cancel( it| (my |the )?order)?( please)?", m):
        r = yield from run_tool(uid, s, "track_order", {})
        if "error" not in r:
            r = yield from run_tool(uid, s, "cancel_order", {"order_id": r["order_id"]})
        yield say(r.get("error") or f"Order {r['order_id']} is cancelled.")
    elif re.search(r"\b(track|where is|status)\b", m):
        r = yield from run_tool(uid, s, "track_order", {})
        yield say(r.get("error") or f"Order {r['order_id']}: {r['status']}.", order=None if "error" in r else r)
    elif re.search(r"\b(checkout|check out|preview)\b", m):
        r = yield from run_tool(uid, s, "preview_order", {})
        if "error" in r:
            yield say(r["error"])
            return
        s["preview"] = r
        yield say(f"Total ₹{r['total']:g} from {r['restaurant']}. {r['note']} Press Confirm or say 'confirm order'.", preview=r)
    elif re.search(r"\b(cart|basket)\b", m) and not m.startswith("add"):
        r = yield from run_tool(uid, s, "view_cart", {})
        yield say(", ".join(f"{i['qty']} × {i['name']}" for i in r["items"]) + f". Total ₹{r['total']:g}." if r["items"] else "Your cart is empty.")
    elif q := re.search(r"\bmake (it|that) (\d+|one|two|three|four|five|six)\b", m):
        cart = yield from run_tool(uid, s, "view_cart", {})
        ids = [i["dish_id"] for i in cart["items"]]
        target = s["last"] if s["last"] in ids else ids[0] if len(ids) == 1 else None
        if not target:
            yield say("Which dish in your cart do you mean?" if ids else "Your cart is empty. Which dish should I add?")
            return
        r = yield from run_tool(uid, s, "add_to_cart", {"dish_id": target, "quantity": NUMBERS.get(q[2]) or int(q[2])})
        s["preview"] = None
        yield say(r.get("error") or f"Updated. Cart total ₹{r['total']:g}.")
    elif pick is not None:
        if len(pick) != 1:
            yield say("Which one do you mean? Say 'add' followed by its number.")
            return
        qty = NUMBERS.get(add[1]) or int(add[1] or s["want_qty"])
        r = yield from run_tool(uid, s, "add_to_cart", {"dish_id": pick[0]["dish_id"], "quantity": qty})
        s["preview"] = None
        if "error" in r:
            yield say(r["error"])
            alt = yield from run_tool(uid, s, "search_restaurants", s["search"])
            yield present(s, alt, "Safer alternatives:")
            return
        s["last"] = pick[0]["dish_id"]
        budget = service.get_prefs(uid)["budget"]
        warn = [f"over your ₹{budget:g} budget"] if budget and r["total"] > budget else []
        warn += ["over ₹2,000, so it will need an extra confirmation"] if r["total"] > 2000 else []
        note = f" That is {' and '.join(warn)}." if warn else ""
        ask = " Do you want to raise your budget or reduce the quantity?" if budget and r["total"] > budget else (" Do you want to go ahead to checkout? You will be asked to confirm twice." if r["total"] > 2000 else " Say 'checkout' when ready.")
        yield say(f"Added {qty} × {pick[0]['dish']}. Cart total ₹{r['total']:g}.{note}{ask}")
    elif re.search(r"\b(cheaper|less spicy|milder|change|swap|replace|instead)\b", m):
        named = [d for d in s["shown"] if any(w in d["dish"].lower().split() for w in m.split() if w not in STOP)]
        old = named[0] if len(named) == 1 else next((d for d in s["shown"] if d["dish_id"] == s["last"]), None)
        if not old:
            yield say("What would you like to change? Tell me a dish or search first.")
            return
        args = dict(s["search"])
        if "cheaper" in m:
            args["max_price"] = old["price"] - 0.01
        if re.search("spicy|milder", m) and old["spice"] is not None:
            args.pop("min_spice", None)
            args["max_spice"] = old["spice"] - 1
        r = yield from run_tool(uid, s, "search_restaurants", args)
        for x in r.get("restaurants", []):
            x["dishes"] = [d for d in x["dishes"] if d["dish_id"] != old["dish_id"]]
        yield present(s, r, "Alternatives:") if "error" not in r else say(r["error"])
    else:
        yield from search(uid, s, m, found)

CONFIRM = re.compile(r"(yes[,.]? (please,? )?)?((go ahead( and)?|please) )?(confirm|place)( (it|(the|my|this)( high value)? order|order|high value order))?( now| please)?")
YES = re.compile(r"yes( please)?|yes,? go ahead|go ahead|yep|yeah")
HEALTH = r"allerg|intoleran|react(s|ion)? (badly )?to|sensitive to|can'?t (eat|have)|cannot (eat|have)|makes? me (ill|sick)"

def confirm(uid, s, m, awaiting):
    """Only the user's own words reach this, never the model."""
    p = s["preview"]
    if not p:
        yield say("There is no order preview to confirm. Say 'checkout' first.")
    elif p["high_value"] and s.get("hv") != p["confirmation_id"]:
        s["hv"] = p["confirmation_id"]
        r = yield from run_tool(uid, s, "place_order", {"confirmation_id": p["confirmation_id"]})  # records that the user was asked; refused by design
        yield say(f"This order is ₹{p['total']:g}, over ₹2,000. Reply 'confirm' once more to place it, or change the cart.", preview=p)
    else:
        r = yield from run_tool(uid, s, "place_order", {"confirmation_id": p["confirmation_id"], "confirm_high_value": bool(p["high_value"])})
        s["preview"] = None
        yield say(r.get("error") or f"Order {r['order_id']} is placed.", order=None if "error" in r else r)

def chat(uid, message):
    s = session(uid)
    awaiting, s["await"] = s.get("await", False), False
    m = message.lower().replace("’", "'").strip(" .!?")
    new = expand(stated_allergens(m)) - s["avoid"]
    if new:  # enforced before either engine sees the message
        s["avoid"] |= new
        s["preview"] = None
        saved = bool(re.search(HEALTH, m))
        removed = service.add_allergies(uid, sorted(new)) if saved else service.restrict(uid, sorted(s["avoid"]))
        note = f"I saved {', '.join(sorted(new))} to your allergies. " if saved else ""
        if removed:
            note += f"For your safety I removed {', '.join(removed)} from your cart."
        if note:
            yield say(note.strip())
    if CONFIRM.fullmatch(m) or (awaiting and YES.fullmatch(m)):
        yield from confirm(uid, s, m, awaiting)
        return
    for event in engine(uid, s, message):
        if event["type"] == "reply" and event.get("preview"):
            s["await"] = True  # a bare "yes" counts only straight after a preview
        yield event

def engine(uid, s, message):
    if ai.enabled():
        acted = False
        try:
            for event in ai.run(uid, s, message, run_tool, say):
                acted |= event["type"] == "trace"
                yield event
            return
        except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError) as e:
            busy = getattr(getattr(e, "response", None), "status_code", None) == 429
            reason = "The free AI limit is reached" if busy else "The AI model is unavailable"
            if acted:  # do not run the request twice
                yield say(f"{reason}. Some steps above did run; please check your cart.", engine="basic")
                return
            yield say(f"{reason}, so I'm using the basic assistant.", engine="basic")
    for event in rules(uid, s, message):
        yield {**event, "engine": "basic"} if event["type"] == "reply" else event
