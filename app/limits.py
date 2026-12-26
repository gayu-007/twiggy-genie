"""In-memory sliding-window rate limits (single server process)."""
import ipaddress, os, time
from collections import defaultdict, deque
from fastapi import HTTPException

HITS = defaultdict(deque)

def check(name, key, limit, seconds=60):
    now = time.monotonic()
    if len(HITS) > 10000:
        HITS.clear()
    q = HITS[name, key]
    while q and q[0] <= now - seconds:
        q.popleft()
    if len(q) >= limit:
        raise HTTPException(429, "Too many requests. Please wait a minute.", {"Retry-After": str(seconds)})
    q.append(now)

def _networks():
    raw = os.getenv("TRUSTED_PROXIES", "").strip()
    if raw == "*":
        return "*"
    nets = []
    for part in raw.split(","):
        try:
            nets.append(ipaddress.ip_network(part.strip(), strict=False)) if part.strip() else None
        except ValueError:
            pass
    return nets

def _inside(ip, nets):
    try:
        return any(ipaddress.ip_address(ip) in n for n in nets)
    except ValueError:
        return False

def client_ip(request):
    """The address used for rate limits. X-Forwarded-For is believed only when the direct peer is a configured trusted proxy
    (TRUSTED_PROXIES = comma-separated IPs/CIDRs, or * when the app is reachable only through one platform proxy).
    The list is read from the right: the last entry was added by our own proxy; entries further left are client-controlled."""
    peer = request.client.host if request.client else "?"
    trusted = _networks()
    if not trusted or (trusted != "*" and not _inside(peer, trusted)):
        return peer
    for hop in reversed([h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]):
        if trusted == "*" or not _inside(hop, trusted):
            try:
                ipaddress.ip_address(hop)
            except ValueError:
                return peer
            return hop
    return peer
