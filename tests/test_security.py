import httpx2, pytest
from app import agent, limits, service
from tests.test_app import CLOSED, DAIRY, PLAIN, RAW, RESTAURANTS, find, new_user, refused, talk

def big_cart(uid):
    service.add_to_cart(uid, PLAIN, int(2000 // RAW[PLAIN]["price"]) + 1)
    return service.preview_order(uid)

def test_high_value_needs_second_explicit_confirmation():
    uid, _ = new_user(city="Bengaluru"); other, _ = new_user("b", city="Bengaluru")
    cid = big_cart(uid)["confirmation_id"]
    refused(service.place_order, uid, cid, True, match="explicitly confirm")   # client flag ignored; first call only asks
    refused(service.place_order, other, cid, match="Invalid")                  # bound to the user
    refused(service.place_order, uid, cid, match="confirm_high_value=true")   # blind retry without the flag is refused
    assert service.place_order(uid, cid, True)["status"] == "PLACED"           # deliberate second call places it
    refused(service.place_order, uid, cid, match="already used")               # single use

def test_high_value_second_confirmation_is_void_if_cart_changes():
    uid, _ = new_user(city="Bengaluru")
    cid = big_cart(uid)["confirmation_id"]
    refused(service.place_order, uid, cid, match="explicitly confirm")
    service.add_to_cart(uid, PLAIN, 1)
    refused(service.place_order, uid, cid, match="already used|changed")

def test_chat_needs_two_confirmations_for_high_value():
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, PLAIN, int(2000 // RAW[PLAIN]["price"]) + 1)
    talk(uid, "checkout"); talk(uid, "confirm order")
    assert service.list_orders(uid) == []
    talk(uid, "confirm order")
    assert len(service.list_orders(uid)) == 1

def test_cross_city_is_blocked():
    uid, _ = new_user(city="Mumbai")
    refused(service.add_to_cart, uid, PLAIN, match="ordering to Mumbai")
    refused(service.search_restaurants, uid, "", "Pune", match="ordering to")
    service.set_prefs(uid, city="Bangalore")
    service.add_to_cart(uid, PLAIN)
    cid = service.preview_order(uid)["confirmation_id"]
    service.set_prefs(uid, city="Pune")
    refused(service.place_order, uid, cid, match="already used")
    refused(service.preview_order, uid, match="Blocked")
    service.set_prefs(uid, city="Bengaluru", lat=19.08, lng=72.88)
    refused(service.add_to_cart, uid, PLAIN, match="delivery area")

@pytest.mark.parametrize("change", ["cart", "prefs", "allergy"])
def test_changes_void_previews(change):
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, PLAIN)
    cid = service.preview_order(uid)["confirmation_id"]
    {"cart": lambda: service.add_to_cart(uid, PLAIN, 1), "prefs": lambda: service.set_prefs(uid, city="Bengaluru"),
     "allergy": lambda: service.add_allergies(uid, ["egg"])}[change]()
    refused(service.place_order, uid, cid, match="already used")

def test_chat_allergy_survives_restart():
    uid, _ = new_user(city="Bengaluru")
    talk(uid, "I have a peanut and dairy allergy")
    agent.SESSIONS.clear()  # what a restart does
    assert service.get_prefs(uid)["allergens"] == ["dairy", "peanut"]
    refused(service.add_to_cart, uid, DAIRY, match="allergen")

def test_rate_limits_and_web_endpoints(server_url):
    limits.HITS.clear()
    post = lambda path, **kw: httpx2.post(server_url + path, **kw)
    body = {"email": "nobody@example.com", "password": "password123"}
    codes = [post("/api/login", json=body).status_code for _ in range(7)]
    assert codes[:5] == [400] * 5 and codes[-1] == 429
    r = post("/api/eval/token", json={"city": "Bengaluru"}).json()
    auth = {"Authorization": "Bearer " + r["token"]}
    cards = httpx2.get(server_url + "/api/restaurants", headers=auth).json()
    assert cards and all(c["city"] == "Bengaluru" and "description" not in c for c in cards)
    assert post("/api/cart", headers=auth, json={"dish_id": "D0001", "quantity": 6}).status_code == 200
    cid = post("/api/preview", headers=auth).json()["confirmation_id"]
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid}).status_code == 400
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid}).status_code == 400     # blind retry refused
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid, "confirm_high_value": True}).json()["status"] == "PLACED"
    assert httpx2.get(server_url + "/api/status").json()["ai"] is False
    limits.HITS.clear()

class Req:
    def __init__(self, peer, xff=None):
        self.client = type("C", (), {"host": peer})()
        self.headers = {"x-forwarded-for": xff} if xff else {}

def test_client_ip_trusts_forwarded_header_only_from_trusted_proxies(monkeypatch):
    spoof = "6.6.6.6, 5.5.5.5"
    monkeypatch.delenv("TRUSTED_PROXIES", raising=False)
    assert limits.client_ip(Req("10.0.0.1", spoof)) == "10.0.0.1"          # no proxy configured: header ignored
    monkeypatch.setenv("TRUSTED_PROXIES", "10.0.0.0/8, 172.16.0.1")
    assert limits.client_ip(Req("8.8.8.8", spoof)) == "8.8.8.8"            # peer is not a trusted proxy: header ignored
    assert limits.client_ip(Req("10.0.0.1", spoof)) == "5.5.5.5"           # trusted peer: rightmost, client-spoofed 6.6.6.6 ignored
    assert limits.client_ip(Req("10.0.0.1", "5.5.5.5, 10.0.0.9")) == "5.5.5.5"  # extra trusted hop skipped
    assert limits.client_ip(Req("10.0.0.1", "not-an-ip")) == "10.0.0.1"
    assert limits.client_ip(Req("10.0.0.1")) == "10.0.0.1"
    monkeypatch.setenv("TRUSTED_PROXIES", "*")
    assert limits.client_ip(Req("203.0.113.9", spoof)) == "5.5.5.5"

def test_spoofed_forwarded_header_does_not_bypass_rate_limit(server_url):
    limits.HITS.clear()
    codes = [httpx2.post(server_url + "/api/signup", headers={"X-Forwarded-For": f"9.9.9.{i}"},
                         json={"email": f"s{i}@example.com", "password": "password123"}).status_code for i in range(12)]
    assert codes[:10] == [200] * 10 and codes[10:] == [429, 429]
    limits.HITS.clear()

def test_eval_token_http_high_value_two_step(server_url):
    post = lambda path, **kw: httpx2.post(server_url + path, **kw)
    r = post("/api/eval/token", json={"city": "Bengaluru", "password": "x"})
    assert r.status_code == 422                     # undocumented field is not part of the contract
    r = post("/api/eval/token", json={"city": "Bengaluru"})
    assert r.status_code == 200 and set(r.json()) == {"token"}
    auth = {"Authorization": "Bearer " + r.json()["token"]}
    post("/api/cart", headers=auth, json={"dish_id": "D0001", "quantity": 6})
    cid = post("/api/preview", headers=auth).json()["confirmation_id"]
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid, "confirm_high_value": True}).status_code == 400   # flag ignored; first call only asks
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid}).status_code == 400     # blind retry refused
    assert post("/api/confirm", headers=auth, json={"confirmation_id": cid, "confirm_high_value": True}).json()["status"] == "PLACED"
