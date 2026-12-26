"""Regression tests for the general parser fixes behind the holdout failures (202, 204, 205). Rules, not sentences: each test varies the wording."""
import pytest
from app import agent, service
from tests.test_app import RAW, new_user

def say(uid, text):
    ev = list(agent.chat(uid, text))
    return ev[-1], [e for e in ev if e["type"] == "trace"]

def shown(reply):
    return [RAW[d["dish_id"]] for d in reply.get("receipts", [])]

def user(diet, allergens, city, name):
    uid, _ = new_user(name, city=city)
    service.set_prefs(uid, diet, allergens, None, city)
    return uid

@pytest.mark.parametrize("text", ["Anything with noodles? I react badly to peanuts", "noodles please, peanuts make me sick", "I have a reaction to peanuts, any noodles?"])
def test_reaction_wording_is_an_allergy_and_filler_is_ignored(text):
    uid = user("none", [], "Mumbai", "n")
    reply, _ = say(uid, text)
    dishes = shown(reply)
    assert dishes and all("Noodles" in d["name"] and "peanut" not in d["allergens"] for d in dishes)
    assert "peanut" in service.get_prefs(uid)["allergens"] or "peanut" in agent.session(uid)["avoid"]

@pytest.mark.parametrize("text", ["any seafood you'd recommend?", "I'm craving some seafood", "seafood please"])
def test_category_word_searches_every_member_through_the_tools(text):
    uid = user("none", ["shellfish"], "Hyderabad", "s")
    reply, traces = say(uid, text)
    dishes = shown(reply)
    assert len({t["args"]["query"] for t in traces if t["tool"] == "search_restaurants"}) >= 3   # fish, prawn, crab searched
    assert dishes and all("Fish" in d["name"] and "shellfish" not in d["allergens"] for d in dishes)

def test_category_never_bypasses_allergy_or_diet():
    uid = user("vegetarian", [], "Hyderabad", "v")
    reply, _ = say(uid, "any seafood?")
    assert all(d["veg_type"] != "nonveg" for d in shown(reply))   # vegetarians get no fish, prawn or crab (only labelled alternatives)

@pytest.mark.parametrize("text", ["hey", "hi", "hello there", "Hi!", "namaste"])
def test_greeting_gets_one_clarifying_question_not_a_search(text):
    uid = user("none", [], "Delhi", "g")
    reply, traces = say(uid, text)
    assert "mood for" in reply["text"] and not traces

def test_unknown_dish_alone_is_still_reported_not_ignored():
    uid = user("none", [], "Delhi", "u")
    reply, _ = say(uid, "pizza")
    assert "can't offer" in reply["text"] or "Nothing open" in reply["text"]

def test_genuinely_unavailable_holdout_cases_stay_unavailable():
    pune = user("vegetarian", ["dairy"], "Pune", "p")
    r = say(pune, "Need a sweet treat but I can't have milk products")[0]                    # every Pune dessert has dairy
    assert "can't offer" in r["text"] and all("dairy" not in d["allergens"] for d in shown(r))
    hyd = user("none", ["tree_nut"], "Hyderabad", "h")
    r = say(hyd, "dessert with no cashews or almonds")[0]                                     # no desserts in Hyderabad
    assert "can't offer" in r["text"] and all("tree_nut" not in d["allergens"] for d in shown(r))
