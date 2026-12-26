import json, logging, os, secrets
from typing import Literal
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from . import agent, ai, data, db, limits, mcp_server, service

mcp_app = mcp_server.build_app()
ROOT = Path(__file__).parent.parent

@asynccontextmanager
async def lifespan(_):
    db.init()
    logging.warning("loaded restaurants=%d dishes=%d skipped=%d", *data.load(os.getenv("DATA_DIR", ROOT / "data")))
    async with mcp_server.mcp.session_manager.run():
        yield

app = FastAPI(title="Twiggy Genie", lifespan=lifespan)

def user(authorization: str = Header("")):
    uid = service.user_for(authorization.removeprefix("Bearer "))
    if not uid:
        raise HTTPException(401, "Please log in.")
    return uid

@app.middleware("http")
async def require_mcp_token(request, call_next):
    if request.url.path.startswith("/mcp") and not service.user_for(request.headers.get("authorization", "").removeprefix("Bearer ")):
        return JSONResponse({"error": "A valid bearer token is required."}, 401, {"WWW-Authenticate": "Bearer"})
    return await call_next(request)

@app.exception_handler(service.Refused)
def refused(_, e):
    return JSONResponse({"detail": str(e)}, 400)

class Creds(BaseModel):
    email: str = Field(max_length=200); password: str = Field(max_length=128)

class Prefs(BaseModel):
    diet: str = "none"; allergens: list[str] = Field([], max_length=20); budget: float | None = None; city: str | None = Field(None, max_length=40)
    lat: float | None = None; lng: float | None = None; address: str | None = Field(None, max_length=200)

class Message(BaseModel):
    message: str = Field(min_length=1, max_length=500)

class Confirm(BaseModel):
    confirmation_id: str; confirm_high_value: bool = False

class CartItem(BaseModel):
    dish_id: str = Field(max_length=40); quantity: int = Field(ge=0, le=20)

class Cancel(BaseModel):
    order_id: str = Field(max_length=40)

def limit(name, per_minute):
    def guard(request: Request):
        limits.check(name, limits.client_ip(request), per_minute)
    return Depends(guard)

class EvalProfile(BaseModel):
    """Official profile: {"diet": veg|jain|eggetarian|nonveg, "allergens": [...], "city": "...", "budget": 500}.
    Flat, or wrapped as {"profile": {...}}. Unknown fields are rejected so a typo cannot drop an allergy."""
    model_config = ConfigDict(extra="forbid")
    diet: Literal["none", "nonveg", "veg", "eggetarian", "vegetarian", "vegan", "jain"] = "none"
    allergens: list[str] = Field([], max_length=20)
    city: str | None = Field(None, max_length=40)
    budget: float | None = Field(None, gt=0, le=100000)

    @model_validator(mode="before")
    @classmethod
    def unwrap(cls, body):
        return body["profile"] if isinstance(body, dict) and set(body) == {"profile"} else body

@app.post("/api/eval/token")
def eval_token(p: EvalProfile, request: Request):
    """Fresh, isolated user per call. Open by design for the competition graders. The response holds only the token."""
    limits.check("eval", limits.client_ip(request), int(os.getenv("EVAL_TOKENS_PER_MINUTE", "300")))
    limits.check("eval-global", "all", 1000)  # hard ceiling even if every client appears to share one IP
    # The password is the caller's own (never returned) or random and unknown to everyone. Nothing secret is ever in the response.
    token = service.signup(f"eval-{secrets.token_hex(8)}@eval.local", secrets.token_urlsafe(24))
    diet = {"veg": "vegetarian", "nonveg": "none", "eggetarian": "eggetarian"}.get(p.diet, p.diet)
    service.set_prefs(service.user_for(token), diet, p.allergens, p.budget, p.city)
    return {"token": token}

@app.post("/api/signup", dependencies=[limit("signup", 10)])
def signup(c: Creds):
    return {"token": service.signup(c.email, c.password)}

@app.post("/api/login", dependencies=[limit("login", 20)])
def login(c: Creds):
    limits.check("login-email", c.email.strip().lower(), 5)
    return {"token": service.login(c.email, c.password)}

@app.get("/api/me")
def me(uid=Depends(user)):
    return service.get_prefs(uid)

@app.put("/api/me")
def update(p: Prefs, uid=Depends(user)):
    return service.set_prefs(uid, **p.model_dump())

@app.get("/api/cart")
def cart(uid=Depends(user)):
    return service.view_cart(uid)

@app.post("/api/confirm")
def confirm(c: Confirm, uid=Depends(user)):
    """The Confirm button. Over Rs 2000 the first call is refused and a second explicit call with the same ID places it."""
    return service.place_order(uid, c.confirmation_id, c.confirm_high_value)

@app.post("/api/cart")
def set_item(i: CartItem, uid=Depends(user)):
    return service.add_to_cart(uid, i.dish_id, i.quantity)

@app.post("/api/preview")
def preview(uid=Depends(user)):
    return service.preview_order(uid, sorted(agent.session(uid)["avoid"]))

@app.get("/api/restaurants")
def restaurants(q: str = "", cuisine: str = "", open_only: bool = False, uid=Depends(user)):
    return service.browse(uid, q[:60], cuisine[:40], open_only)

@app.get("/api/menu/{restaurant_id}")
def menu(restaurant_id: str, uid=Depends(user)):
    return service.get_menu(uid, restaurant_id)

@app.get("/api/orders")
def orders(uid=Depends(user)):
    return service.list_orders(uid)

@app.post("/api/cancel")
def cancel(c: Cancel, uid=Depends(user)):
    return service.cancel_order(uid, c.order_id)

@app.get("/api/status")
def status():
    """Which engine is active. Never exposes the key."""
    return {"ai": ai.enabled(), "model": ai.model() if ai.enabled() else None}

@app.get("/api/order")
def order(uid=Depends(user)):
    return service.track_order(uid)

@app.post("/api/chat")
def chat(m: Message, uid=Depends(user)):
    """Streams one JSON event per line: tool traces first, then the reply."""
    limits.check("chat", uid, 30)
    return StreamingResponse((json.dumps(e) + "\n" for e in agent.chat(uid, m.message)), media_type="application/x-ndjson")

@app.get("/api/eval")
def evaluation():
    f = ROOT / "evaluation" / "results.json"
    return json.loads(f.read_text()) if f.exists() else {"run": None}

@app.get("/")
def home():
    return FileResponse(Path(__file__).parent.parent / "static" / "index.html")

app.mount("/", mcp_app)
