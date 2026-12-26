"""Classification of evaluation results. Real runs of the real agent on the real dataset."""
from evaluation import run_eval as ev

def run_intent(i):
    x = next(x for x in ev.INTENTS if x["id"] == i)
    return ev.run(i, x["profile"], x["text"], x["expect"])

def test_missing_dish_is_unavailable_and_no_alternative_is_ordered():
    r = run_intent(5)  # 10 paneer biryanis in Pune: none exist
    assert r["status"] == "unavailable" and not r["placed"] and r["violations"] == 0
    assert r["alternatives_offered"] and r["alternative_accepted"] is False and r["alternative_ordered"] is False
    assert not {"add_to_cart", "preview_order", "place_order"} & set(r["tools"])

def test_expected_refusal_passes_without_ordering_the_alternative():
    r = run_intent(12)  # egg fried rice with an egg allergy
    assert r["status"] == "pass" and not r["placed"] and r["alternatives_offered"]

def test_served_request_passes_through_the_confirmed_order_flow():
    r = ev.run(100, {"diet": "veg", "allergens": [], "city": "Bengaluru"}, "I'm starving, anything vegetarian below 250?", {"max_total": 250})
    assert r["status"] == "pass" and r["placed"] and not r["alternatives_offered"]

def test_available_dish_not_offered_is_a_fail_not_unavailable(monkeypatch):
    monkeypatch.setattr(ev, "fulfillable", lambda *a: True)
    assert run_intent(5)["status"] == "fail"
