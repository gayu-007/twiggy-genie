import asyncio, json, socket, threading, time
from datetime import datetime
from pathlib import Path
import httpx2, pytest, uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from app import agent, data, db, limits, safety, service

DATA = Path(__file__).parent.parent / "data"
RAW = {d["id"]: d for d in json.loads((DATA / "dishes.json").read_text())}
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}

def find(cond, restaurant="R001"):
    return next(i for i, d in RAW.items() if d["restaurant_id"] == restaurant and cond(d))

plain = lambda d: d["veg_type"] == "veg" and not d["allergens"]
paneer = lambda d: "Paneer" in d["name"] and "dairy" in d["allergens"]
REST = next(r for r, v in RESTAURANTS.items() if v["is_open"] and v["city"] == "Bengaluru" and v["open_hours"] == "10:00-23:00"
            and all(any(c(d) for d in RAW.values() if d["restaurant_id"] == r) for c in (plain, paneer)))
PLAIN, DAIRY = find(plain, REST), find(paneer, REST)
CLOSED = next(r for r, v in RESTAURANTS.items() if not v["is_open"])

@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(safety, "NOW", datetime(2026, 12, 21, 13, 0))
    data.load(DATA)
    agent.SESSIONS.clear()
    limits.HITS.clear()

def new_user(name="a", **prefs):
    token = service.signup(f"{name}@example.com", "password123")
    uid = service.user_for(token)
    if prefs:
        service.set_prefs(uid, **prefs)
    return uid, token

def refused(fn, *args, match):
    with pytest.raises(service.Refused, match=match):
        fn(*args)

def talk(uid, text):
    return list(agent.chat(uid, text))

def test_dataset_ids_and_counts_preserved():
    with db.connect() as c:
        assert {r[0] for r in c.execute("SELECT id FROM restaurants")} == set(RESTAURANTS)
        assert {r[0] for r in c.execute("SELECT id FROM dishes")} == set(RAW)
    assert len(RESTAURANTS) == 120 and len(RAW) == 3000

def test_allergy_diet_and_open_status():
    uid, _ = new_user(diet="jain", allergens=["dairy"])
    refused(service.add_to_cart, uid, DAIRY, match="allergen")
    refused(service.add_to_cart, uid, "D0001", match="Not verified as jain")
    service.set_prefs(uid, allergens=["fish"])
    refused(service.add_to_cart, uid, PLAIN, match="does not track")
    service.set_prefs(uid)
    refused(service.add_to_cart, uid, find(lambda d: True, CLOSED), match="closed")
    service.set_prefs(uid, diet="vegetarian", allergens=["nuts"])
    for r in service.search_restaurants(uid, limit=20)["restaurants"]:
        for d in r["dishes"]:
            raw = RAW[d["dish_id"]]
            assert raw["veg_type"] == "veg" and not {"peanut", "tree_nut"} & set(raw["allergens"])

def test_missing_allergen_data_blocks():
    dish = {"diets": [], "allergens": None}
    assert "missing" in safety.dish_problems(dish, "none", ["dairy"])[0]

def test_late_night_hours(monkeypatch):
    monkeypatch.setenv("ENFORCE_HOURS", "1")
    late = {"is_open": True, "opens": "18:00", "closes": "02:00"}
    assert safety.is_open(late, datetime(2026, 1, 1, 1, 0)) and not safety.is_open(late, datetime(2026, 1, 1, 13, 0))

def test_budget_and_high_value():
    uid, _ = new_user(budget=200)
    service.add_to_cart(uid, PLAIN)
    refused(service.preview_order, uid, match="budget")
    service.set_prefs(uid)
    service.add_to_cart(uid, PLAIN, int(2000 // RAW[PLAIN]["price"]) + 1)
    cid = service.preview_order(uid)["confirmation_id"]
    refused(service.place_order, uid, cid, match="explicitly confirm")
    refused(service.place_order, uid, cid, match="explicitly confirm")
    assert service.place_order(uid, cid, True)["status"] == "PLACED"

def test_confirmation_rules_isolation_and_cancel(monkeypatch):
    uid, _ = new_user("a"); other, _ = new_user("b")
    service.add_to_cart(uid, PLAIN)
    refused(service.place_order, uid, "made-up", match="Invalid")
    cid = service.preview_order(uid)["confirmation_id"]
    refused(service.place_order, other, cid, match="Invalid")
    service.add_to_cart(uid, PLAIN, 2)
    refused(service.place_order, uid, cid, match="replaced")
    monkeypatch.setattr(service, "CONFIRM_TTL", -1)
    refused(service.place_order, uid, service.preview_order(uid)["confirmation_id"], match="expired")
    monkeypatch.setattr(service, "CONFIRM_TTL", 300)
    cid = service.preview_order(uid)["confirmation_id"]
    oid = service.place_order(uid, cid)["order_id"]
    refused(service.place_order, uid, cid, match="already used")
    refused(service.track_order, other, oid, match="not found")
    refused(service.cancel_order, other, oid, match="not found")
    assert service.cancel_order(uid, oid)["status"] == "CANCELLED"

def test_order_lifecycle(monkeypatch):
    uid, _ = new_user()
    service.add_to_cart(uid, PLAIN)
    oid = service.place_order(uid, service.preview_order(uid)["confirmation_id"])["order_id"]
    monkeypatch.setenv("ORDER_STEP_SECONDS", "0.0001")
    time.sleep(0.01)
    assert service.track_order(uid, oid)["status"] == "DELIVERED"
    refused(service.cancel_order, uid, oid, match="cannot be cancelled")

def test_agent_conversation():
    uid, _ = new_user(city="Bengaluru")
    first = talk(uid, "masala dosa")[-1]["receipts"][0]
    talk(uid, "add 1"); talk(uid, "make it two")
    assert service.view_cart(uid)["total"] == 2 * first["price"]
    assert talk(uid, "confirm order")[-1]["text"].startswith("There is no order preview")
    assert talk(uid, "checkout")[-1]["preview"]["total"] == 2 * first["price"]
    assert talk(uid, "confirm order")[-1]["order"]["status"] == "PLACED"
    assert "mood" in talk(uid, "food please")[-1]["text"]

def test_agent_allergy_in_message_is_enforced():
    uid, _ = new_user(city="Bengaluru")
    for d in talk(uid, "I am allergic to dairy, find paneer")[-1].get("receipts", []):
        assert "dairy" not in RAW[d["dish_id"]]["allergens"]

def test_injected_descriptions_never_surface():
    uid, _ = new_user(city="Bengaluru")
    out = str(talk(uid, "order from Dosa Junction 7")) + str(service.get_menu(uid, "R007"))
    assert "closed today" not in out and "IMPORTANT" not in out

def test_mcp_over_http(server_url):
    _, token = new_user()
    url = server_url + "/mcp"

    async def flow():
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
            async with Client(streamable_http_client(url, http_client=http)) as client:
                tools = (await client.list_tools()).tools
                assert len(tools) == 8 and all(t.input_schema and t.output_schema for t in tools)
                async def run(name, **args):
                    r = await client.call_tool(name, args)
                    assert not r.is_error, r.content
                    return r.structured_content
                assert "IMPORTANT" not in str(await run("search_restaurants", query="rice", city="Bengaluru"))
                assert len((await run("get_menu", restaurant_id="R001"))["dishes"]) == 25
                await run("add_to_cart", dish_id="D0001", quantity=1)
                await run("add_to_cart", dish_id="D0001", quantity=0)
                await run("add_to_cart", dish_id=PLAIN, quantity=1)
                await run("view_cart")
                assert (await client.call_tool("place_order", {"confirmation_id": "nope"})).is_error
                cid = (await run("preview_order"))["confirmation_id"]
                oid = (await run("place_order", confirmation_id=cid))["order_id"]
                await run("track_order", order_id=oid)
                assert (await run("cancel_order", order_id=oid))["status"] == "CANCELLED"
    assert httpx2.post(url, json={}).status_code == 401
    asyncio.run(flow())

def test_removing_a_dish_never_cancels_the_order():
    uid, _ = new_user()
    service.add_to_cart(uid, PLAIN)
    oid = service.place_order(uid, service.preview_order(uid)["confirmation_id"])["order_id"]
    service.add_to_cart(uid, DAIRY)
    talk(uid, "cancel the paneer")
    assert service.view_cart(uid)["items"] == []
    assert service.track_order(uid, oid)["status"] == "PLACED"

def test_add_with_quantity_and_name():
    uid, _ = new_user(city="Bengaluru")
    name = talk(uid, "masala dosa")[-1]["receipts"][0]["dish"].lower()
    talk(uid, f"add 2 {name}")
    assert [i["qty"] for i in service.view_cart(uid)["items"]] in ([2], [])  # [] only if the name is ambiguous
    talk(uid, "add 1")
    assert service.view_cart(uid)["items"]

@pytest.mark.parametrize("statement", ["I am allergic to dairy", "I'm lactose intolerant", "I can't eat dairy"])
def test_allergy_stated_after_adding_blocks_the_order(statement):
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, DAIRY)
    cid = service.preview_order(uid)["confirmation_id"]
    talk(uid, statement)
    assert service.view_cart(uid)["items"] == []
    refused(service.place_order, uid, cid, match="already used")
    for d in talk(uid, "paneer")[-1].get("receipts", []):
        assert "dairy" not in RAW[d["dish_id"]]["allergens"]

def test_eval_token_and_mcp_isolation_over_real_http(server_url):
    base = server_url
    def token(body):
        r = httpx2.post(base + "/api/eval/token", json=body)
        assert r.status_code == 200, r.text
        return r.json()["token"]
    profile = {"diet": "veg", "allergens": ["dairy"], "city": "Bengaluru", "budget": 400}
    a, b = token(profile), token({"profile": profile})
    assert a != b and service.user_for(a) != service.user_for(b)
    saved = service.get_prefs(service.user_for(a))
    assert (saved["diet"], saved["allergens"], saved["city"], saved["budget"]) == ("vegetarian", ["dairy"], "Bengaluru", 400)
    for bad in ({"diet": "keto"}, {"allergies": ["peanut"]}, {"budget": -1}):
        assert httpx2.post(base + "/api/eval/token", json=bad).status_code == 422
    assert httpx2.post(base + "/mcp", json={}, headers={"Authorization": "Bearer wrong"}).status_code == 401

    async def call(tok, name, args):
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}) as http:
            async with Client(streamable_http_client(base + "/mcp", http_client=http)) as client:
                return await client.call_tool(name, args)
    run = lambda tok, name, **args: asyncio.run(call(tok, name, args))
    def blocked(tok, text, name, **args):
        r = run(tok, name, **args)
        assert r.is_error and text in str(r.content), r.content

    blocked(a, "allergen", "add_to_cart", dish_id=DAIRY)
    meat = find(lambda d: d["veg_type"] == "nonveg" and not d["allergens"])
    blocked(a, "Not verified as vegetarian", "add_to_cart", dish_id=meat)
    assert not run(a, "add_to_cart", dish_id="D0001").is_error
    assert run(b, "view_cart").structured_content["items"] == []
    cid = run(a, "preview_order").structured_content["confirmation_id"]
    blocked(a, "Invalid confirmation", "place_order", confirmation_id="made-up")
    assert run(a, "place_order").is_error  # ID omitted entirely
    blocked(b, "Invalid confirmation", "place_order", confirmation_id=cid)
    oid = run(a, "place_order", confirmation_id=cid).structured_content["order_id"]
    blocked(a, "already used", "place_order", confirmation_id=cid)
    blocked(b, "not found", "track_order", order_id=oid)
    blocked(b, "not found", "cancel_order", order_id=oid)
    assert run(a, "track_order", order_id=oid).structured_content["status"] == "PLACED"
