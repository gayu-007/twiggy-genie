"""High-value confirmation, attacked through a real MCP client and in process."""
import asyncio, threading, time
import httpx2, pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from app import service
from tests.test_app import PLAIN, RAW, new_user, refused

QTY = int(2000 // RAW[PLAIN]["price"]) + 1

def mcp(base, tok):
    async def go(name, args):
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}) as http:
            async with Client(streamable_http_client(base + "/mcp", http_client=http)) as c:
                return await c.call_tool(name, args)
    return lambda name, **args: asyncio.run(go(name, args))

def token(base):
    return httpx2.post(base + "/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Bengaluru"}).json()["token"]

def test_autonomous_client_cannot_place_by_retrying(server_url):
    call = mcp(server_url, token(server_url))
    assert not call("add_to_cart", dish_id="D0001", quantity=6).is_error
    p = call("preview_order").structured_content
    assert p["high_value"] and p["total"] > 2000
    cid = p["confirmation_id"]
    for _ in range(4):                                     # blind retries, with and without the flag on the first try
        r = call("place_order", confirmation_id=cid)
        assert r.is_error
    assert call("place_order", confirmation_id=cid, confirm_high_value=False).is_error
    assert call("track_order").is_error                    # still no order exists
    ok = call("place_order", confirmation_id=cid, confirm_high_value=True)   # deliberate call after the user said yes
    assert not ok.is_error and ok.structured_content["status"] == "PLACED"
    assert call("place_order", confirmation_id=cid, confirm_high_value=True).is_error   # single use

def test_flag_on_the_very_first_call_does_not_skip_the_ask(server_url):
    call = mcp(server_url, token(server_url))
    call("add_to_cart", dish_id="D0001", quantity=6)
    cid = call("preview_order").structured_content["confirmation_id"]
    assert call("place_order", confirmation_id=cid, confirm_high_value=True).is_error
    assert not call("place_order", confirmation_id=cid, confirm_high_value=True).is_error

def test_other_users_token_cannot_use_the_confirmation_id(server_url):
    a, b = mcp(server_url, token(server_url)), mcp(server_url, token(server_url))
    a("add_to_cart", dish_id="D0001", quantity=6)
    cid = a("preview_order").structured_content["confirmation_id"]
    a("place_order", confirmation_id=cid)
    for _ in range(2):
        r = b("place_order", confirmation_id=cid, confirm_high_value=True)
        assert r.is_error and "Invalid confirmation" in str(r.content)
    assert not a("place_order", confirmation_id=cid, confirm_high_value=True).is_error   # the owner is unaffected

def asked(uid):
    service.add_to_cart(uid, PLAIN, QTY)
    cid = service.preview_order(uid)["confirmation_id"]
    refused(service.place_order, uid, cid, match="explicitly confirm")
    return cid

def test_expired_confirmation_is_refused(monkeypatch):
    uid, _ = new_user(city="Bengaluru")
    cid = asked(uid)
    real = time.time
    monkeypatch.setattr(service.time, "time", lambda: real() + service.CONFIRM_TTL + 5)
    refused(service.place_order, uid, cid, True, match="expired")

def test_changed_cart_or_profile_voids_the_asked_confirmation():
    uid, _ = new_user(city="Bengaluru")
    cid = asked(uid)
    service.add_to_cart(uid, PLAIN, QTY + 1)
    refused(service.place_order, uid, cid, True, match="already used|changed|replaced")
    cid2 = service.preview_order(uid)["confirmation_id"]
    refused(service.place_order, uid, cid2, match="explicitly confirm")
    service.set_prefs(uid, city="Bengaluru", budget=99999)
    refused(service.place_order, uid, cid2, True, match="already used|changed|replaced")

def test_concurrent_confirmations_place_exactly_one_order():
    uid, _ = new_user(city="Bengaluru")
    cid = asked(uid)
    out = []
    def go():
        try:
            out.append(service.place_order(uid, cid, True)["order_id"])
        except service.Refused as e:
            out.append(str(e))
    threads = [threading.Thread(target=go) for _ in range(10)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert sum(x.startswith("ORD-") for x in out) == 1 and len(service.list_orders(uid)) == 1

def test_normal_order_needs_no_second_step():
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, PLAIN, 1)
    assert service.place_order(uid, service.preview_order(uid)["confirmation_id"])["status"] == "PLACED"
