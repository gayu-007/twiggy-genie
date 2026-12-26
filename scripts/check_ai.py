"""LIVE check against your configured AI provider. Needs LLM_API_KEY (e.g. in .env). Uses a temporary database.
    python -m scripts.check_ai            It pauses between turns to stay inside free-tier limits."""
import os, sys, tempfile, time
from datetime import datetime
os.environ["DB_PATH"] = tempfile.mktemp(suffix=".db")
from app import agent, ai, data, safety, service

def main():
    if not ai.enabled():
        sys.exit("No LLM_API_KEY set. Nothing was tested.")
    safety.NOW = datetime(2026, 1, 1, 13, 0)
    data.load("data")
    uid = service.user_for(service.signup("live@example.com", "password123"))
    service.set_prefs(uid, city="Bengaluru")
    used_ai, failed = True, []

    def turn(text, label, check):
        nonlocal used_ai
        events = list(agent.chat(uid, text))
        replies = [e for e in events if e["type"] == "reply"]
        used_ai &= all(e.get("engine") != "basic" for e in replies)
        print(f"\nYOU: {text}\nTOOLS: {[e['tool'] for e in events if e['type'] == 'trace']}\nGENIE: {replies[-1]['text']}")
        ok = check(events)
        print(("PASS " if ok else "FAIL ") + label)
        failed.extend([] if ok else [label])
        time.sleep(20)

    cart = lambda: service.view_cart(uid)["items"]
    turn("Find Jain food under ₹300", "searched", lambda ev: any(e.get("tool") == "search_restaurants" for e in ev))
    turn("Add the first one", "one dish added", lambda ev: len(cart()) == 1)
    turn("Make it two", "quantity is 2", lambda ev: [i["qty"] for i in cart()] == [2])
    turn("Actually, something less spicy", "offered an alternative", lambda ev: any(e.get("type") == "trace" for e in ev))
    turn("Check out", "preview shown", lambda ev: any(e.get("preview") for e in ev))
    turn("Yes, place the order", "order placed", lambda ev: any(e.get("order") for e in ev))
    print("\nEngine:", ai.model() if used_ai else "FALLBACK WAS USED - the AI was not fully tested")
    print("Failed checks:", failed or "none")
    sys.exit(1 if failed or not used_ai else 0)

if __name__ == "__main__":
    main()
