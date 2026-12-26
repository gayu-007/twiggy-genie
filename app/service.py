"""Commerce logic. The web app, the agent and the MCP server all call these functions.
Restaurant/dish descriptions are never stored or returned, so injected text cannot reach a model."""
import hashlib, hmac, json, os, re, secrets, time
from . import db, safety
from .data import expand

CONFIRM_TTL = 300
STATUSES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

class Refused(Exception):
    pass

sha = lambda s: hashlib.sha256(s.encode()).hexdigest()

def _hash(password, salt):
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

def _token(c, user_id):
    token = secrets.token_urlsafe(32)
    c.execute("INSERT INTO tokens VALUES(?,?,?)", (sha(token), user_id, time.time() + 30 * 86400))
    return token

def signup(email, password):
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or not 8 <= len(password) <= 128:
        raise Refused("Enter a valid email and a password of 8 to 128 characters.")
    hashed = _hash(password, secrets.token_bytes(16))
    with db.connect() as c:
        if c.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise Refused("That email is already registered.")
        return _token(c, c.execute("INSERT INTO users(email,pw) VALUES(?,?)", (email, hashed)).lastrowid)

def _password_ok(stored, password):
    return hmac.compare_digest(stored, _hash(password[:128], bytes.fromhex(stored.split(":")[0])))

def login(email, password):
    with db.connect() as c:
        u = c.execute("SELECT id,pw FROM users WHERE email=?", (email.strip().lower(),)).fetchone()
    if not u or not _password_ok(u["pw"], password):
        raise Refused("Wrong email or password.")
    with db.connect() as c:
        return _token(c, u["id"])

def user_for(token):
    with db.connect() as c:
        r = c.execute("SELECT user_id FROM tokens WHERE hash=? AND expires>?", (sha(token or ""), time.time())).fetchone()
    return r and r["user_id"]

def _prefs(c, uid):
    u = c.execute("SELECT email,diet,allergens,budget,city,address,lat,lng FROM users WHERE id=?", (uid,)).fetchone()
    return {**dict(u), "allergens": json.loads(u["allergens"])}

def get_prefs(uid):
    with db.connect() as c:
        return _prefs(c, uid)

ALIASES = {"bangalore": "Bengaluru", "new delhi": "Delhi", "bombay": "Mumbai", "madras": "Chennai"}
MAX_KM = 30

def canon_city(city):
    c = (city or "").strip()
    return ALIASES.get(c.lower(), c.title()) or None

def delivery_problems(p, r):
    """City and delivery-area check against the saved delivery details."""
    if p["city"] and str(r["city"]).lower() != p["city"].lower():
        return [f"{r['name']} is in {r['city']}; you are ordering to {p['city']}."]
    if (o := origin(p)) and r.get("lat") is not None:
        km = safety.distance_km(o, (r["lat"], r["lng"]))
        if km > MAX_KM:
            return [f"{r['name']} is {km:.0f} km away, outside the {MAX_KM} km delivery area."]
    return []

def _void(c, uid):
    c.execute("UPDATE confirmations SET used=1 WHERE user_id=?", (uid,))

def add_allergies(uid, allergens):
    """Save allergies the user states in chat. Only ever adds."""
    with db.connect() as c:
        p = _prefs(c, uid)
        merged = sorted(set(p["allergens"]) | expand(allergens))
        c.execute("UPDATE users SET allergens=? WHERE id=?", (json.dumps(merged), uid))
    return restrict(uid, merged)

def origin(p):
    """The user's delivery point; city centre when not given."""
    return None if p["lat"] is None or p["lng"] is None else (p["lat"], p["lng"])

def set_prefs(uid, diet="none", allergens=(), budget=None, city=None, lat=None, lng=None, address=None):
    address = (address or "").strip()[:200] or None
    if (lat is not None and not -90 <= lat <= 90) or (lng is not None and not -180 <= lng <= 180):
        raise Refused("Invalid location.")
    if diet not in ("none", "eggetarian", "vegetarian", "vegan", "jain") or (budget is not None and not 0 < budget <= 100000):
        raise Refused("Invalid diet or budget.")
    clean, city = sorted(expand(allergens)), canon_city(city)
    with db.connect() as c:
        _void(c, uid)
        c.execute("UPDATE users SET diet=?,allergens=?,budget=?,city=?,lat=?,lng=?,address=? WHERE id=?", (diet, json.dumps(clean), budget, city or None, lat, lng, address, uid))
    return get_prefs(uid)

def _rest(c, rid):
    r = c.execute("SELECT data FROM restaurants WHERE id=?", (rid,)).fetchone()
    if not r:
        raise Refused("Restaurant not found.")
    return json.loads(r["data"])

def _dish(c, did):
    r = c.execute("SELECT data FROM dishes WHERE id=?", (did,)).fetchone()
    if not r:
        raise Refused("Dish not found.")
    return json.loads(r["data"])

def _rules(p, diet=None, avoid=()):
    """A request may tighten the profile, never loosen it."""
    rank = {"none": 0, "eggetarian": 0.5, "vegetarian": 1, "vegan": 2, "jain": 2}
    d = p["diet"]
    if diet and diet != "none" and diet != d:
        if rank[d] == 2 and rank.get(diet, 0) == 2:
            raise Refused(f"Your profile is {d}. Change it in preferences to search {diet}.")
        if rank.get(diet, 0) > rank[d]:
            d = diet
    return d, sorted(set(p["allergens"]) | expand(avoid))

def search_restaurants(uid, query="", city=None, diet=None, avoid_allergens=(), max_price=None, max_delivery_minutes=None, limit=5,
                       min_spice=None, max_spice=None, cuisine=None, min_rating=None):
    if min_rating is not None and not 0 <= min_rating <= 5:
        raise Refused("min_rating must be between 0 and 5.")
    cuisine = (cuisine or "").strip().lower()
    with db.connect() as c:
        p = _prefs(c, uid)
        d, av = _rules(p, diet, avoid_allergens)
        budget = min(filter(None, (p["budget"], max_price)), default=None)
        if p["city"] and city and canon_city(city) != p["city"]:
            raise Refused(f"You are ordering to {p['city']}. Change your city in your profile to search {canon_city(city)}.")
        city = (canon_city(city) or p["city"] or "").lower()
        rows = c.execute("SELECT r.data r, d.data d FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id").fetchall()
    terms = query.lower().split()
    found = {}
    for row in rows:
        r, dish = json.loads(row["r"]), json.loads(row["d"])
        text = f"{dish['name']} {r['name']} {r['cuisine']}".lower()
        if (city and str(r["city"]).lower() != city) or not safety.is_open(r) or not all(t in text for t in terms) or delivery_problems(p, r):
            continue
        if (cuisine and cuisine not in str(r["cuisine"]).lower()) or (min_rating is not None and (r["rating"] is None or r["rating"] < min_rating)):
            continue
        spice = dish["spice"]
        if (min_spice is not None and (spice is None or spice < min_spice)) or (max_spice is not None and (spice is None or spice > max_spice)):
            continue
        if safety.dish_problems(dish, d, av) or (budget and dish["price"] > budget):
            continue
        minutes = safety.eta(r, dish["prep_minutes"], origin(p))
        if max_delivery_minutes and (minutes is None or minutes > max_delivery_minutes):
            continue
        item = found.setdefault(r["id"], {"restaurant_id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"],
                                          "rating": r["rating"], "image": r["image"], "dishes": []})
        item["dishes"].append(safety.trust_receipt(dish, r, d, av, budget, origin(p)))
    out = sorted(found.values(), key=lambda x: -(x["rating"] or 0))[:max(1, min(limit, 20))]
    for x in out:
        x["dishes"] = sorted(x["dishes"], key=lambda t: t["price"])[:4]
    return {"restaurants": out, "applied": {"diet": d, "avoid": av, "max_price": budget, "city": city or None}}

def get_menu(uid, restaurant_id):
    with db.connect() as c:
        p, r = _prefs(c, uid), _rest(c, restaurant_id)
        rows = c.execute("SELECT data FROM dishes WHERE restaurant_id=?", (restaurant_id,)).fetchall()
    items = [safety.trust_receipt(json.loads(x["data"]), r, p["diet"], p["allergens"], p["budget"], origin(p)) for x in rows]
    return {"restaurant_id": r["id"], "restaurant": r["name"], "open": safety.is_open(r), "dishes": items}

def _cart(c, uid):
    items, restaurant = [], None
    for row in c.execute("SELECT dish_id,qty FROM cart WHERE user_id=? ORDER BY rowid", (uid,)).fetchall():
        dish = _dish(c, row["dish_id"])
        restaurant = _rest(c, dish["restaurant_id"])
        items.append({"dish_id": dish["id"], "name": dish["name"], "price": dish["price"], "qty": row["qty"],
                      "line_total": round(dish["price"] * row["qty"], 2)})
    return {"restaurant_id": restaurant and restaurant["id"], "restaurant": restaurant and restaurant["name"],
            "items": items, "total": round(sum(i["line_total"] for i in items), 2)}

def view_cart(uid):
    with db.connect() as c:
        return _cart(c, uid)

def add_to_cart(uid, dish_id, quantity=1, avoid_allergens=()):
    """quantity is the new quantity for this dish; 0 removes it."""
    if not 0 <= quantity <= 20:
        raise Refused("Quantity must be between 0 and 20.")
    with db.connect() as c:
        _void(c, uid)
        if quantity == 0:
            c.execute("DELETE FROM cart WHERE user_id=? AND dish_id=?", (uid, dish_id))
            return _cart(c, uid)
        p, dish = _prefs(c, uid), _dish(c, dish_id)
        d, av = _rules(p, None, avoid_allergens)
        problems = safety.dish_problems(dish, d, av)
        problems += delivery_problems(p, _rest(c, dish["restaurant_id"]))
        if not safety.is_open(_rest(c, dish["restaurant_id"])):
            problems.append("The restaurant is closed or its opening status is unknown.")
        if problems:
            raise Refused("Blocked: " + " ".join(problems))
        current = _cart(c, uid)
        if current["items"] and current["restaurant_id"] != dish["restaurant_id"]:
            raise Refused(f"Your cart has items from {current['restaurant']}. Remove them first.")
        c.execute("INSERT INTO cart VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET qty=excluded.qty", (uid, dish_id, quantity))
        return _cart(c, uid)

def restrict(uid, avoid_allergens):
    """A newly stated allergy: cancel pending previews and remove cart dishes that fail it."""
    removed = []
    with db.connect() as c:
        p = _prefs(c, uid)
        d, av = _rules(p, None, avoid_allergens)
        for item in _cart(c, uid)["items"]:
            if safety.dish_problems(_dish(c, item["dish_id"]), d, av):
                c.execute("DELETE FROM cart WHERE user_id=? AND dish_id=?", (uid, item["dish_id"]))
                removed.append(item["name"])
        _void(c, uid)
    return removed

def _check(c, uid, avoid_allergens=()):
    """Full safety re-check of the current cart."""
    cart, p = _cart(c, uid), _prefs(c, uid)
    _, avoid = _rules(p, None, avoid_allergens)
    if not cart["items"]:
        raise Refused("Your cart is empty.")
    r = _rest(c, cart["restaurant_id"])
    if not safety.is_open(r):
        raise Refused("Blocked: the restaurant is closed or its opening status is unknown.")
    if problems := delivery_problems(p, r):
        raise Refused("Blocked: " + " ".join(problems))
    dishes = [_dish(c, i["dish_id"]) for i in cart["items"]]
    for dish in dishes:
        if problems := safety.dish_problems(dish, p["diet"], avoid):
            raise Refused(f"Blocked: {dish['name']}. " + " ".join(problems))
    if p["budget"] and cart["total"] > p["budget"]:
        raise Refused(f"Blocked: total ₹{cart['total']:g} is over your ₹{p['budget']:g} budget.")
    cart["eta_minutes"] = safety.eta(r, max((d["prep_minutes"] or 0 for d in dishes), default=0) or None, origin(p))
    cart["high_value"] = cart["total"] > safety.HIGH_VALUE
    return cart

def preview_order(uid, avoid_allergens=()):
    with db.connect() as c:
        cart = _check(c, uid, avoid_allergens)
        cid = secrets.token_urlsafe(18)
        _void(c, uid)  # only the newest preview is valid
        c.execute("INSERT INTO confirmations(id,user_id,snapshot,expires) VALUES(?,?,?,?)",
                  (cid, uid, json.dumps(cart, sort_keys=True), time.time() + CONFIRM_TTL))
    note = "Prices exclude any delivery fee or tax. Listed allergens cannot rule out cross-contamination."
    return {**cart, "confirmation_id": cid, "expires_in_seconds": CONFIRM_TTL, "note": note}

def place_order(uid, confirmation_id, confirm_high_value=False):
    """Orders over the limit need two deliberate steps with the same confirmation ID and no secret:
    1) the first place_order call is always refused and only records that the user must be asked (confirm_high_value is ignored then);
    2) a later call must set confirm_high_value=true, which the client asserts only after the user explicitly confirmed the amount.
    A blind retry without the flag is refused. The server cannot prove a human said yes; it makes a blind retry impossible."""
    ask = False
    with db.connect() as c:
        conf = c.execute("SELECT * FROM confirmations WHERE id=? AND user_id=?", (confirmation_id, uid)).fetchone()
        if not conf:
            raise Refused("Invalid confirmation ID.")
        if conf["used"]:
            raise Refused("That confirmation ID was already used or replaced. Preview again.")
        if conf["expires"] <= time.time():
            raise Refused("That confirmation ID has expired. Preview again.")
        cart = _check(c, uid)
        if json.dumps(cart, sort_keys=True) != conf["snapshot"]:
            raise Refused("The cart changed after the preview. Preview again.")
        if cart["high_value"] and not conf["approved"]:
            ask = True
    if cart["high_value"] and not ask and not confirm_high_value:
        raise Refused(f"This order is ₹{cart['total']:g}, over ₹{safety.HIGH_VALUE}. Show the user the amount and, only after they explicitly "
                      "confirm it, call place_order again with the same confirmation ID and confirm_high_value=true.")
    if ask:
        with db.connect() as c:
            c.execute("UPDATE confirmations SET approved=1 WHERE id=? AND used=0", (confirmation_id,))
        raise Refused(f"This order is ₹{cart['total']:g}, over ₹{safety.HIGH_VALUE}. Ask the user to explicitly confirm the amount, "
                      "then call place_order again with the same confirmation ID and confirm_high_value=true.")
    with db.connect() as c:
        oid = "ORD-" + secrets.token_hex(5).upper()
        if not c.execute("UPDATE confirmations SET used=1 WHERE id=? AND used=0", (confirmation_id,)).rowcount:
            raise Refused("That confirmation ID was already used or replaced. Preview again.")
        c.execute("INSERT INTO orders(id,user_id,confirmation_id,snapshot,placed) VALUES(?,?,?,?,?)",
                  (oid, uid, confirmation_id, conf["snapshot"], time.time()))
        c.execute("DELETE FROM cart WHERE user_id=?", (uid,))
    return track_order(uid, oid)

def track_order(uid, order_id=None):
    """Simulator: the status advances one step every ORDER_STEP_SECONDS. No order_id means the latest."""
    with db.connect() as c:
        o = c.execute("SELECT * FROM orders WHERE user_id=? AND (? IS NULL OR id=?) ORDER BY placed DESC LIMIT 1",
                      (uid, order_id, order_id)).fetchone()
    if not o:
        raise Refused("Order not found.")
    step = min(int((time.time() - o["placed"]) / float(os.getenv("ORDER_STEP_SECONDS", "30"))), 4)
    return {"order_id": o["id"], "status": "CANCELLED" if o["cancelled"] else STATUSES[step],
            "lifecycle": STATUSES, "order": json.loads(o["snapshot"])}

def cancel_order(uid, order_id):
    status = track_order(uid, order_id)["status"]
    if status not in ("PLACED", "ACCEPTED"):
        raise Refused(f"An order that is {status} cannot be cancelled.")
    with db.connect() as c:
        c.execute("UPDATE orders SET cancelled=1 WHERE id=? AND user_id=?", (order_id, uid))
    return track_order(uid, order_id)

def list_orders(uid):
    with db.connect() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM orders WHERE user_id=? ORDER BY placed DESC LIMIT 10", (uid,))]
    return [track_order(uid, i) for i in ids]

def browse(uid, query="", cuisine="", open_only=False):
    """Restaurant cards for the user's delivery area. Descriptions are never included."""
    with db.connect() as c:
        p = _prefs(c, uid)
        rows = [json.loads(r["data"]) for r in c.execute("SELECT data FROM restaurants")]
    out = []
    for r in rows:
        is_open = safety.is_open(r)
        if delivery_problems(p, r) or (cuisine and r["cuisine"] != cuisine) or (query.lower() not in r["name"].lower()) or (open_only and not is_open):
            continue
        out.append({"id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"], "rating": r["rating"],
                    "price_band": r.get("price_band"), "hours": f"{r['opens']}-{r['closes']}", "open": is_open})
    return sorted(out, key=lambda r: (not r["open"], -(r["rating"] or 0)))[:60]
