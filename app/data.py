"""Dataset loader. Accepts JSON or CSV. IDs are preserved exactly.
Field aliases are GUESSES until checked against the real dataset: run `python -m app.data <folder>`."""
import csv, json, re, sys
from pathlib import Path
from . import db

def pick(row, *names):
    low = {k.lower(): v for k, v in row.items()}
    for n in names:
        if low.get(n) not in (None, ""):
            return low[n]

def num(v):
    try:
        return float(str(v).replace("₹", "").replace(",", ""))
    except (TypeError, ValueError):
        return None

def flag(v):
    s = str(v).strip().lower()
    return True if s in ("true", "1", "yes", "open") else False if s in ("false", "0", "no", "closed") else None

def words(v):
    if isinstance(v, str):
        v = re.split(r"[;,|]", v.strip("[] "))
    return [str(x).strip(" '\"").lower() for x in (v or []) if str(x).strip(" '\"")]

ALLERGEN_ALIASES = {"milk": "dairy", "lactose": "dairy", "peanuts": "peanut", "groundnut": "peanut", "eggs": "egg",
                    "soya": "soy", "tree nut": "tree_nut", "tree nuts": "tree_nut", "tree_nuts": "tree_nut", "wheat": "gluten",
                    "cashew": "tree_nut", "almond": "tree_nut", "shell fish": "shellfish", "prawn": "shellfish"}

def allergen(a):
    a = a.strip().lower()
    return ALLERGEN_ALIASES.get(a, a)

def expand(names):
    """Canonical allergen set. A bare 'nuts' covers peanuts and tree nuts."""
    out = set()
    for a in names:
        a = a.strip().lower()
        out |= {"peanut", "tree_nut"} if a in ("nut", "nuts") else {allergen(a)} if a else set()
    return out

def allergens(row):
    """None = unknown. [] = dataset explicitly lists none."""
    low = {k.lower(): v for k, v in row.items()}
    raw = next((low[k] for k in ("allergens", "allergen_info", "allergen") if k in low), None)
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "unknown", "n/a", "not available")):
        return None
    w = words(raw)
    if "unknown" in w:
        return None
    return sorted({allergen(x) for x in w if x != "none"})

def diets(row):
    tags = set()
    for k in ("diet", "diet_type", "dietary_tags", "diet_tags", "tags", "category", "food_type"):
        tags |= {t.replace("-", "").replace("_", "").replace(" ", "") for t in words(pick(row, k))}
    for key, tag in (("is_veg", "vegetarian"), ("is_vegetarian", "vegetarian"), ("is_vegan", "vegan"), ("is_jain", "jain")):
        f = flag(pick(row, key))
        if f:
            tags.add(tag)
        elif f is False and tag == "vegetarian":
            tags.add("nonveg")
    kind = str(pick(row, "veg_type") or "").strip().lower()
    tags |= {kind} if kind else set()
    if flag(pick(row, "jain_friendly")):
        tags.add("jain")
    if kind in ("egg", "nonveg"):
        return [] if tags & {"veg", "vegetarian", "vegan", "jain"} else [kind]
    out = set()
    if "veg" in tags or "vegetarian" in tags:
        out.add("vegetarian")
    for t in ("vegan", "jain"):
        if t in tags:
            out |= {t, "vegetarian"}
    if tags & {"nonveg", "nonvegetarian"}:
        return [] if out else ["nonveg"]  # contradictory data counts as unverified
    return sorted(out)

def hours(r):
    both = str(pick(r, "open_hours") or "").split("-")
    return both if len(both) == 2 else (pick(r, "opening_time", "opens_at"), pick(r, "closing_time", "closes_at"))

def restaurant(r):
    opens, closes = hours(r)
    return {"id": str(pick(r, "restaurant_id", "id")), "name": pick(r, "name", "restaurant_name"),
            "city": pick(r, "city"), "cuisine": str(pick(r, "cuisine", "cuisines") or ""),
            "rating": num(pick(r, "rating")), "price_band": num(pick(r, "price_band")), "is_open": flag(pick(r, "is_open", "open", "status")),
            "opens": opens, "closes": closes,
            "distance_km": num(pick(r, "distance_km", "distance")), "prep_minutes": num(pick(r, "prep_time_minutes", "avg_prep_time", "prep_time", "preparation_time")),
            "lat": num(pick(r, "lat", "latitude")), "lng": num(pick(r, "lng", "lon", "longitude")),
            "image": pick(r, "image_url", "image")}

def dish(d, rid=None):
    spice = num(pick(d, "spice_level", "spiciness"))
    return {"rating": num(pick(d, "rating")), "id": str(pick(d, "dish_id", "item_id", "id")), "restaurant_id": str(rid or pick(d, "restaurant_id")),
            "name": pick(d, "name", "dish_name"), "price": num(pick(d, "price", "price_inr", "cost")),
            "diets": diets(d), "allergens": allergens(d), "spice": None if spice is None else int(spice),
            "prep_minutes": num(pick(d, "prep_minutes", "prep_time_minutes", "prep_time", "preparation_time")),
            "available": flag(pick(d, "available", "is_available")) is not False, "image": pick(d, "image_url", "image")}

def read(folder):
    rs, ds = [], []
    files = sorted(Path(folder).glob("*"))
    jsons = {f.stem for f in files if f.suffix == ".json"}
    for f in files:
        if f.suffix == ".csv" and f.stem in jsons:  # same records twice; JSON keeps types
            continue
        if f.suffix == ".csv":
            with open(f, newline="", encoding="utf-8-sig") as h:
                content = list(csv.DictReader(h))
        elif f.suffix == ".json":
            content = json.loads(f.read_text(encoding="utf-8"))
        else:
            continue
        name = f.stem.lower()
        if "intent" in name or "eval" in name:
            continue
        if isinstance(content, dict):
            rs += content.get("restaurants", [])
            ds += content.get("dishes", []) or content.get("menu_items", [])
        elif "restaurant" in name:
            rs += content
        elif "dish" in name or "menu" in name:
            ds += content
    nested = [(d, pick(r, "restaurant_id", "id")) for r in rs for d in (r.get("menu") or r.get("dishes") or []) if isinstance(d, dict)]
    return [restaurant(r) for r in rs], [dish(d) for d in ds] + [dish(d, i) for d, i in nested]

def load(folder):
    """Returns (restaurants, dishes, skipped). Raises if the folder has no usable data."""
    rs, ds = read(folder)
    ids = {r["id"] for r in rs}
    good = [d for d in ds if d["id"] != "None" and d["name"] and d["price"] is not None and d["restaurant_id"] in ids]
    rs = [r for r in rs if r["id"] != "None" and r["name"]]
    if not rs or not good:
        raise ValueError(f"No usable restaurants/dishes in {folder}")
    db.init()
    with db.connect() as c:
        for r in rs:
            c.execute("INSERT INTO restaurants VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", (r["id"], json.dumps(r)))
        for d in good:
            c.execute("INSERT INTO dishes VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", (d["id"], d["restaurant_id"], json.dumps(d)))
    return len(rs), len(good), len(ds) - len(good)

if __name__ == "__main__":
    print("restaurants=%d dishes=%d skipped=%d" % load(sys.argv[1]))
    rs, ds = read(sys.argv[1])
    print("unknown allergens:", sum(d["allergens"] is None for d in ds), "| unverified diet:", sum(not d["diets"] for d in ds),
          "| unknown open status:", sum(r["is_open"] is None and not r["opens"] for r in rs))
