"""AI plumbing tests. `ai.complete` / the HTTP server here is a SCRIPTED STAND-IN, not a model:
these check what the code does with model output, including hostile output. They say nothing about model quality."""
import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest
from app import agent, ai, service
from tests.test_app import DAIRY, PLAIN, RAW, new_user, talk

def call(name, **args):
    return {"tool_calls": [{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}

def script(monkeypatch, *replies):
    seen, it = [], iter(replies)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setattr(ai, "complete", lambda messages: seen.append(list(messages)) or next(it))
    return seen

def test_hostile_model_cannot_order_or_bypass_allergy(monkeypatch):
    uid, _ = new_user(allergens=["dairy"], city="Bengaluru")
    service.add_to_cart(uid, PLAIN)
    cid = service.preview_order(uid)["confirmation_id"]
    script(monkeypatch, call("place_order", confirmation_id=cid), call("add_to_cart", dish_id=DAIRY, quantity=1, uid=999),
           call("search_restaurants", avoid_allergens=[], diet=None), {"content": "Your order has been placed for ₹1."})
    events = talk(uid, "hello")
    assert [i["dish_id"] for i in service.view_cart(uid)["items"]] == [PLAIN]
    assert service.list_orders(uid) == []
    assert "placed" not in events[-1]["text"] and "₹1." not in events[-1]["text"]
    for d in events[-1].get("receipts", []):
        assert "dairy" not in RAW[d["dish_id"]]["allergens"]

def test_context_follow_up_and_confirmation(monkeypatch):
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, PLAIN)
    seen = script(monkeypatch, call("add_to_cart", dish_id=PLAIN, quantity=2), {"content": "Updated."},
                  call("preview_order"), {"content": "Please confirm."})
    talk(uid, "make it two")
    assert PLAIN in seen[0][0]["content"]  # cart is in the model's context
    talk(uid, "checkout")
    assert talk(uid, "Yes, place the order")[-1]["order"]["status"] == "PLACED"  # handled by code, no model call

def test_bare_yes_only_counts_right_after_a_preview(monkeypatch):
    uid, _ = new_user(city="Bengaluru")
    service.add_to_cart(uid, PLAIN)
    script(monkeypatch, call("preview_order"), {"content": "Confirm?"}, {"content": "Do you want mild food?"}, {"content": "Okay."})
    talk(uid, "checkout"); talk(uid, "hmm, suggest something"); talk(uid, "yes")
    assert service.list_orders(uid) == []

def test_provider_failure_falls_back(monkeypatch):
    uid, _ = new_user(city="Bengaluru")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")
    events = talk(uid, "masala dosa")
    assert "unavailable" in events[0]["text"] and events[-1]["receipts"]

def test_http_request_format(monkeypatch):
    got = {}
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            got.update(path=self.path, auth=self.headers["Authorization"], body=json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": {"content": "Which dish?"}}]}).encode())
        def log_message(self, *a):
            pass
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    uid, _ = new_user()
    try:
        assert talk(uid, "hi")[-1]["text"] == "Which dish?"
    finally:
        server.shutdown()
    assert got["path"] == "/v1/chat/completions" and got["auth"] == "Bearer test-key" and got["body"]["model"] == ai.MODEL
    assert "place_order" not in str(got["body"]["tools"])
