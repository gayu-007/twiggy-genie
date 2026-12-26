"""Remote MCP server (Streamable HTTP, /mcp). The bearer token decides which user the tools act for."""
from typing import Annotated
from pydantic import BaseModel, Field
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from . import service

class Receipt(BaseModel):
    dish_id: str; dish: str; price: float; restaurant_id: str; restaurant: str; diet: str; allergen_check: str
    within_budget: bool | None; eta_minutes: int | None; spice: int | None; image: str | None
    why: str; safe: bool; problems: list[str]; rating: float | None; cuisine: str; tags: list[str]

class Restaurant(BaseModel):
    restaurant_id: str; name: str; city: str | None; cuisine: str; rating: float | None; image: str | None; dishes: list[Receipt]

class Search(BaseModel):
    restaurants: list[Restaurant]; applied: dict

class Menu(BaseModel):
    restaurant_id: str; restaurant: str; open: bool; dishes: list[Receipt]

class Item(BaseModel):
    dish_id: str; name: str; price: float; qty: int; line_total: float

class Cart(BaseModel):
    restaurant_id: str | None; restaurant: str | None; items: list[Item]; total: float

class Priced(Cart):
    eta_minutes: int | None; high_value: bool

class Preview(Priced):
    confirmation_id: str; expires_in_seconds: int; note: str

class Order(BaseModel):
    order_id: str; status: str; lifecycle: list[str]; order: Priced

mcp = MCPServer("Twiggy Genie", instructions="Food ordering. Always show the preview_order result to the user and get explicit approval before place_order.")

def call(ctx: Context, fn, *args):
    uid = service.user_for((ctx.headers or {}).get("authorization", "").removeprefix("Bearer "))
    if not uid:
        raise ToolError("Invalid or expired bearer token.")
    try:
        return fn(uid, *args)
    except service.Refused as e:
        raise ToolError(str(e))

@mcp.tool()
def search_restaurants(ctx: Context, query: str = "", city: str | None = None, diet: str | None = None,
                       avoid_allergens: list[str] = [], max_price: float | None = None,
                       max_delivery_minutes: int | None = None, min_spice: int | None = None,
                       max_spice: int | None = None,
                       cuisine: str | None = None, min_rating: float | None = None) -> Search:
    """Find open restaurants with dishes that pass the user's safety rules. Optional filters: cuisine (e.g. "Biryani"), min_rating (0-5)."""
    return Search(**call(ctx, service.search_restaurants, query, city, diet, avoid_allergens, max_price, max_delivery_minutes, 5, min_spice, max_spice, cuisine, min_rating))

@mcp.tool()
def get_menu(ctx: Context, restaurant_id: str) -> Menu:
    """Menu with a safety verdict per dish."""
    return Menu(**call(ctx, service.get_menu, restaurant_id))

@mcp.tool()
def add_to_cart(ctx: Context, dish_id: str, quantity: Annotated[int, Field(ge=0, le=20)] = 1) -> Cart:
    """Set a dish's quantity in the cart (0 removes it)."""
    return Cart(**call(ctx, service.add_to_cart, dish_id, quantity))

@mcp.tool()
def view_cart(ctx: Context) -> Cart:
    """Show the cart."""
    return Cart(**call(ctx, service.view_cart))

@mcp.tool()
def preview_order(ctx: Context) -> Preview:
    """Validate the cart and issue a short-lived, single-use confirmation ID."""
    return Preview(**call(ctx, service.preview_order))

@mcp.tool()
def place_order(ctx: Context, confirmation_id: str, confirm_high_value: bool = False) -> Order:
    """Place the previewed order. Orders over Rs 2000 are refused the first time. Ask the user to
    explicitly confirm the amount, then call again with the same confirmation ID and confirm_high_value=true. Never set the flag
    without the user's explicit yes; without it the order is refused."""
    return Order(**call(ctx, service.place_order, confirmation_id, confirm_high_value))

@mcp.tool()
def track_order(ctx: Context, order_id: str | None = None) -> Order:
    """Order status; defaults to the latest order."""
    return Order(**call(ctx, service.track_order, order_id))

@mcp.tool()
def cancel_order(ctx: Context, order_id: str) -> Order:
    """Cancel an order that is PLACED or ACCEPTED."""
    return Order(**call(ctx, service.cancel_order, order_id))

def build_app():
    # Host checks are off so deployed domains work; every tool call requires a bearer token.
    return mcp.streamable_http_app(stateless_http=True, json_response=True,
                                   transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
