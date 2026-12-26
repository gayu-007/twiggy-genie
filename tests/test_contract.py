"""Official /api/eval/token contract."""
import asyncio, httpx2, pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from app import service, db, safety

NAMES = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}
SPEC = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}

def post(base, body):
    return httpx2.post(base + "/api/eval/token", json=body)

def test_exact_body_and_response(server_url):
    r = post(server_url, SPEC)
    assert r.status_code == 200 and list(r.json()) == ["token"] and isinstance(r.json()["token"], str)

@pytest.mark.parametrize("diet,saved", [("veg", "vegetarian"), ("jain", "jain"), ("eggetarian", "eggetarian"), ("nonveg", "none")])
def test_four_official_diets(server_url, diet, saved):
    r = post(server_url, {**SPEC, "diet": diet})
    assert r.status_code == 200 and set(r.json()) == {"token"}
    p = service.get_prefs(service.user_for(r.json()["token"]))
    assert (p["diet"], p["allergens"], p["city"], p["budget"]) == (saved, ["peanut"], "Bengaluru", 500)

def test_invalid_diet_rejected(server_url):
    assert post(server_url, {**SPEC, "diet": "keto"}).status_code == 422

def test_fresh_users_and_mcp_bearer(server_url):
    a, b = (post(server_url, SPEC).json()["token"] for _ in range(2))
    assert a != b and service.user_for(a) != service.user_for(b)
    async def go(tok, name=None, args=None):
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {tok}"}) as http:
            async with Client(streamable_http_client(server_url + "/mcp", http_client=http)) as c:
                if name is None:
                    return {t.name for t in (await c.list_tools()).tools}
                return await c.call_tool(name, args or {})
    assert asyncio.run(go(a)) == NAMES
    from tests.test_app import find; ok = find(lambda d: d["veg_type"] == "veg" and not d["allergens"])
    assert not asyncio.run(go(a, "add_to_cart", {"dish_id": ok})).is_error
    assert asyncio.run(go(b, "view_cart")).structured_content["items"] == []

def test_eggetarian_rules():
    from tests.test_app import RAW
    with db.connect() as c:
        D = {i: service._dish(c, i) for i in RAW}
    ok = lambda diet, vt: [safety.dish_problems(D[i], diet) for i, d in RAW.items() if d["veg_type"] == vt]
    assert not any(ok("eggetarian", "veg")) and not any(ok("eggetarian", "egg"))      # veg and egg dishes allowed
    assert all(p for p in ok("eggetarian", "nonveg"))                                   # every non-veg dish blocked
    assert all(p for p in ok("vegetarian", "egg"))                                      # plain vegetarian still blocks egg
    egg = next(i for i, d in RAW.items() if d["veg_type"] == "egg" and "egg" in d["allergens"])
    assert safety.dish_problems(D[egg], "eggetarian", ["egg"])                  # egg allergy still blocks
