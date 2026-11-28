"""Who may drive the bench console (bench.jog, bound to 127.0.0.1): this computer's own pages and curl, nothing else.

Binding to loopback keeps other machines out, not other web pages: a page on any site can make the browser send a
request to 127.0.0.1 (a form POST, or DNS rebinding a name to it). So, as hwc.serve.access does for the host server
(without aiohttp, which the bench does not load):
- Host must be a loopback name with the bench's port (a rebound name carries its own Host);
- Origin, when the browser sends one, must be a loopback origin on that port;
- a POST must say Content-Type: application/json (a form cannot, so a cross-site one needs a preflight we never answer).
"""

from __future__ import annotations

from collections.abc import Mapping

LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


def allowed(headers: Mapping[str, str], port: int, method: str = "GET") -> str | None:
    """None when the request may go on; else why it is refused (the 403's body)."""
    get = {k.lower(): v for k, v in headers.items()}.get
    host = get("host")
    if host not in {f"{name}:{port}" for name in LOOPBACK}:
        return f"Host {host!r} is not this computer's bench (127.0.0.1:{port})"
    origin = get("origin")
    if origin is not None and origin not in {f"http://{name}:{port}" for name in LOOPBACK}:
        return f"Origin {origin!r} may not drive the bench"
    if method == "POST" and (get("content-type") or "").split(";")[0].strip().lower() != "application/json":
        return "POST needs Content-Type: application/json"
    return None
