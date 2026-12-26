"""All safety rules live here. Pure functions; no AI involvement."""
from datetime import datetime, timedelta, timezone
from math import asin, cos, radians, sin, sqrt
import os
from .data import expand

HIGH_VALUE = 2000
TRACKED = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}  # allergens the dataset records
NOW = None  # fixed clock for tests and evaluation only
IST = timezone(timedelta(hours=5, minutes=30))
CITY = {"bengaluru": (12.97, 77.59), "bangalore": (12.97, 77.59), "mumbai": (19.08, 72.88), "delhi": (28.61, 77.21),
        "new delhi": (28.61, 77.21), "hyderabad": (17.39, 78.49), "chennai": (13.08, 80.27), "pune": (18.52, 73.86),
        "kolkata": (22.57, 88.36), "ahmedabad": (23.02, 72.57), "jaipur": (26.91, 75.79)}

def diet_ok(diet, dish):
    """eggetarian = vegetarian plus egg dishes; never nonveg."""
    if diet == "eggetarian":
        return bool({"vegetarian", "egg"} & set(dish["diets"]))
    return diet == "none" or diet in dish["diets"]

def dish_problems(dish, diet="none", avoid=()):
    out = []
    if not dish.get("available", True):
        out.append("This dish is unavailable.")
    if not diet_ok(diet, dish):
        out.append(f"Not verified as {diet}.")
    avoid = expand(avoid)
    if untracked := avoid - TRACKED:
        out.append("The dataset does not track " + ", ".join(sorted(untracked)) + ", so no dish can be treated as safe.")
    if avoid:
        if dish["allergens"] is None:
            out.append("Allergen information is missing, so it cannot be treated as safe for you.")
        elif hit := avoid & set(dish["allergens"]):
            out.append("Contains your allergen: " + ", ".join(sorted(hit)) + ".")
    return out

def is_open(r, now=None):
    """Unknown counts as closed."""
    if r.get("is_open") is False:
        return False
    if r.get("opens") and r.get("closes") and os.getenv("ENFORCE_HOURS", "0") == "1":
        t = (now or NOW or datetime.now(IST)).strftime("%H:%M")
        a, b = str(r["opens"]).zfill(5)[:5], str(r["closes"]).zfill(5)[:5]
        return a <= t < b if a < b else (t >= a or t < b)
    return r.get("is_open") is True

def distance_km(a, b):
    p, q, s, t = map(radians, (*a, *b))
    return 12742 * asin(sqrt(sin((s - p) / 2) ** 2 + cos(p) * cos(s) * sin((t - q) / 2) ** 2))

def eta(r, prep=None, origin=None):
    """Minutes = preparation + travel at 25 km/h. None if either part is unknown."""
    km = r.get("distance_km")
    centre = origin or CITY.get(str(r.get("city")).lower())
    if km is None and centre and r.get("lat") is not None and r.get("lng") is not None:
        km = distance_km(centre, (r["lat"], r["lng"]))
    prep = max(filter(None, (prep, r.get("prep_minutes"))), default=None)
    return None if km is None or prep is None else round(prep + km / 25 * 60)

def trust_receipt(dish, r, diet, avoid, budget, origin=None):
    problems = dish_problems(dish, diet, avoid)
    listed = dish["allergens"]
    minutes = eta(r, dish.get("prep_minutes"), origin)
    if not avoid:
        check = "No allergies on file. Listed: " + ("unknown" if listed is None else ", ".join(listed) or "none")
    elif listed is None:
        check = "UNKNOWN: no allergen data"
    elif problems and any("allergen" in p for p in problems):
        check = "FAILED"
    else:
        check = "None of your allergens are listed. Cross-contamination cannot be ruled out."
    within = None if budget is None else dish["price"] <= budget
    why = ["meets your dietary rule" if diet != "none" else "matches your search"]
    if within:
        why.append(f"₹{dish['price']:g} fits your ₹{budget:g} budget")
    if minutes:
        why.append(f"about {minutes} min delivery")
    return {"dish_id": dish["id"], "dish": dish["name"], "price": dish["price"], "restaurant_id": r["id"], "restaurant": r["name"],
            "diet": "not requested" if diet == "none" else ("verified from dataset" if diet_ok(diet, dish) else "NOT verified"),
            "allergen_check": check, "within_budget": within, "eta_minutes": minutes, "spice": dish["spice"], "tags": dish["diets"], "rating": dish.get("rating"), "cuisine": r["cuisine"],
            "image": dish.get("image"), "why": "; ".join(why), "safe": not problems, "problems": problems}
