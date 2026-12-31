"""Behind Caddy and nginx, does each visitor get a limit of their own?

The per-address limits (`throttle.py`, the global limiter and the login lockout) read `request.client.host`. Behind a proxy that
is the PROXY, unless the server is told which hops to believe, so in the shipped production stack every visitor shared one
allowance. This starts from the value `docker-compose.prod.yml` really ships and drives it through the server's own middleware,
because a setting that is present and a setting that works are two different questions.
Run: PYTHONPATH="src;../data/src" ./.venv/Scripts/python.exe test_forwarded_address.py"""
import asyncio
import pathlib
import re

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

ROOT = pathlib.Path(__file__).resolve().parents[2]
shipped = re.search(r'FORWARDED_ALLOW_IPS: "\$\{FORWARDED_ALLOW_IPS:-([^}]+)\}"', (ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))
assert shipped, "the production compose file no longer says which proxies to believe"
NGINX = (ROOT / "apps/web/nginx.conf").read_text(encoding="utf-8")
assert "X-Forwarded-For $proxy_add_x_forwarded_for" in NGINX, "nginx no longer passes on who asked"
assert "uvicorn aec_api.main:app" in (ROOT / "services/api/Dockerfile").read_text(encoding="utf-8"), "a different server may not read FORWARDED_ALLOW_IPS"


def seen(trusted: str, peer: str, forwarded: str | None) -> str:
    got = {}

    async def app(scope, receive, send):
        got["ip"] = scope["client"][0]
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    asyncio.run(ProxyHeadersMiddleware(app, trusted_hosts=trusted)({"type": "http", "scheme": "http", "client": (peer, 5000), "headers": headers}, None, None))
    return got["ip"]


hops = shipped.group(1)
WEB, CADDY = "172.18.0.5", "172.18.0.2"
# what arrived before the setting existed: two people, one address
assert seen("127.0.0.1", WEB, f"203.0.113.7, {CADDY}") == seen("127.0.0.1", WEB, f"198.51.100.9, {CADDY}") == WEB
# and now: each their own, even one who writes somebody else's address in front
assert seen(hops, WEB, f"203.0.113.7, {CADDY}") == "203.0.113.7"
assert seen(hops, WEB, f"198.51.100.9, {CADDY}") == "198.51.100.9"
assert seen(hops, WEB, f"1.2.3.4, 203.0.113.7, {CADDY}") == "203.0.113.7", "a caller chose their own address"
# nobody outside is believed
assert seen(hops, "203.0.113.7", "1.2.3.4") == "203.0.113.7"
assert "*" not in hops
print("FORWARDED OK - behind the shipped proxies each visitor has an address of their own, and cannot choose another")
