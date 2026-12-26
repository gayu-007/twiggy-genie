"""Phase 1: address, search filters, business-hours rule, dataset facts behind UNAVAILABLE intents, eval-token limits."""
import asyncio, json, sqlite3
from datetime import datetime
import httpx2, pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from app import db, limits, safety, service
from tests.test_app import DATA, RAW, new_user, refused

RESTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
base = lambda d: d["name"].split(" (")[0]

# ---- M1 address
def test_address_saved_trimmed_returned_and_kept_separate_from_city():
    uid, _ = new_user(city="Pune")
    p = service.set_prefs(uid, city="Pune", address="  12 MG Road, near the park  ")
    assert p["address"] == "12 MG Road, near the park" and p["city"] == "Pune"
    assert service.set_prefs(uid, city="Pune")["address"] is None
    assert len(service.set_prefs(uid, address="x" * 500)["address"]) == 200

def test_address_over_http_and_old_database_is_upgraded(server_url, tmp_path, monkeypatch):
    tok = httpx2.post(server_url + "/api/eval/token", json={"city": "Pune"}).json()["token"]
    h = {"Authorization": "Bearer " + tok}
    r = httpx2.put(server_url + "/api/me", headers=h, json={"city": "Pune", "address": "5 FC Road"})
    assert r.status_code == 200 and httpx2.get(server_url + "/api/me", headers=h).json()["address"] == "5 FC Road"
    old = tmp_path / "old.db"
    c = sqlite3.connect(old)
    c.execute("CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT, pw TEXT, diet TEXT, allergens TEXT, budget REAL, city TEXT, lat REAL, lng REAL)")
    c.commit(); c.close()
    monkeypatch.setenv("DB_PATH", str(old)); db.init()
    assert "address" in {x[1] for x in sqlite3.connect(old).execute("PRAGMA table_info(users)")}

# ---- M2 filters
def search(uid, **kw):
    return service.search_restaurants(uid, **kw)["restaurants"]

def test_cuisine_and_min_rating_filters():
    uid, _ = new_user(city="Mumbai")
    everything = search(uid, limit=20)
    cuisines = {r["cuisine"] for r in everything}
    assert len(cuisines) > 1
    one = sorted(cuisines)[0]
    got = search(uid, cuisine=one.upper(), limit=20)
    assert got and all(r["cuisine"] == one for r in got)
    top = search(uid, min_rating=4.5, limit=20)
    assert all(r["rating"] >= 4.5 for r in top) and len(top) < len(everything)
    assert search(uid, cuisine="no-such-cuisine") == []
    with pytest.raises(service.Refused, match="between 0 and 5"):
        service.search_restaurants(uid, min_rating=9)

def test_filters_do_not_loosen_safety():
    uid, _ = new_user(city="Mumbai")
    service.set_prefs(uid, diet="vegetarian", allergens=["dairy"], city="Mumbai")
    for r in search(uid, min_rating=3, limit=20):
        assert all(RAW[d["dish_id"]]["veg_type"] == "veg" and "dairy" not in RAW[d["dish_id"]]["allergens"] for d in r["dishes"])

def test_mcp_search_accepts_new_filters_and_old_calls_still_work(server_url):
    tok = httpx2.post(server_url + "/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Mumbai"}).json()["token"]
    async def go(args):
        async with httpx2.AsyncClient(headers={"Authorization": "Bearer " + tok}) as http:
            async with Client(streamable_http_client(server_url + "/mcp", http_client=http)) as c:
                tools = {t.name: t for t in (await c.list_tools()).tools}
                return tools, await c.call_tool("search_restaurants", args)
    tools, old = asyncio.run(go({"query": "biryani"}))
    props = tools["search_restaurants"].input_schema["properties"]
    assert {"cuisine", "min_rating"} <= set(props) and len(tools) == 8
    assert not old.is_error and old.structured_content["restaurants"]
    _, new = asyncio.run(go({"cuisine": "Biryani", "min_rating": 4.0}))
    rs = new.structured_content["restaurants"]
    assert not new.is_error and all("biryani" in r["cuisine"].lower() and r["rating"] >= 4.0 for r in rs)
    _, bad = asyncio.run(go({"min_rating": 7}))
    assert bad.is_error

# ---- business hours: dataset README says only is_open=false restaurants refuse orders
def test_open_flag_is_authoritative_and_clock_is_optional(monkeypatch):
    night = datetime(2026, 12, 21, 3, 0)
    monkeypatch.setattr(safety, "NOW", night)
    flagged_open = next(r for r in RESTS.values() if r["is_open"] and r["open_hours"] == "10:00-23:00")
    closed = next(r for r in RESTS.values() if not r["is_open"])
    shaped = lambda r: {**r, "opens": r["open_hours"][:5], "closes": r["open_hours"][6:]}
    monkeypatch.delenv("ENFORCE_HOURS", raising=False)
    assert safety.is_open(shaped(flagged_open)) is True       # 03:00, flag says open: README rule
    assert safety.is_open(shaped(closed)) is False           # is_open=false always refuses
    monkeypatch.setenv("ENFORCE_HOURS", "1")
    assert safety.is_open(shaped(flagged_open)) is False     # optional strict mode
    assert safety.is_open(shaped(closed)) is False

# ---- facts behind UNAVAILABLE intents 5, 20, 29, 34 (not a classification change: documents why)
def test_dataset_has_no_dish_for_unavailable_intents():
    city = lambda d: RESTS[d["restaurant_id"]]["city"]
    pune = {base(d) for d in RAW.values() if city(d) == "Pune"}
    assert not any("Biryani" in n for n in pune)                       # intents 5 and 29: no biryani at all in Pune
    sweet = {"Chocolate Brownie", "Fruit Custard", "Gulab Jamun", "Rasmalai"}
    for c in ("Mumbai", "Hyderabad"):                                  # intents 20 and 34
        assert not sweet & {base(d) for d in RAW.values() if city(d) == c}

# ---- eval-token limits
def test_eval_token_rate_limit_is_configurable_and_header_spoof_proof(server_url, monkeypatch):
    limits.HITS.clear()
    monkeypatch.setenv("EVAL_TOKENS_PER_MINUTE", "5")
    codes = [httpx2.post(server_url + "/api/eval/token", json={}, headers={"X-Forwarded-For": f"9.9.9.{i}"}).status_code for i in range(7)]
    assert codes == [200] * 5 + [429] * 2
    limits.HITS.clear()
    monkeypatch.delenv("EVAL_TOKENS_PER_MINUTE")
    assert all(httpx2.post(server_url + "/api/eval/token", json={}).status_code == 200 for _ in range(15))   # a grader burst is fine
    limits.HITS.clear()

def test_address_limit_and_isolation_over_http(server_url):
    mk = lambda: {"Authorization": "Bearer " + httpx2.post(server_url + "/api/eval/token", json={"city": "Pune"}).json()["token"]}
    a, b = mk(), mk()
    body = {"city": "Pune", "lat": 18.52, "lng": 73.85, "budget": 400, "address": "7 Baner Road"}
    assert httpx2.put(server_url + "/api/me", headers=a, json=body).status_code == 200
    assert httpx2.put(server_url + "/api/me", headers=a, json={**body, "address": "x" * 201}).status_code == 422
    me = httpx2.get(server_url + "/api/me", headers=a).json()
    assert (me["address"], me["city"], me["lat"], me["lng"], me["budget"]) == ("7 Baner Road", "Pune", 18.52, 73.85, 400)   # failed update changed nothing
    assert httpx2.get(server_url + "/api/me", headers=b).json()["address"] is None                                           # not shared with other users
