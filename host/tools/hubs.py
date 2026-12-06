"""GET /api/hubs (sp2.hubs/1): the machines a person can switch the playground between — one hub per machine (the sim's, the real
one's: deploy/endpoints.json services with a `page`) — each as it answers now, for the page's switcher (web/control/hubswitch.js).

Which machine a tab looks at is that tab's (its URL), never shared: switching one browser never moves another off the machine it
is watching. What is shared is each machine's state, because each has one host (every page on a hub sees the same machine).

Each hub is the others' sibling (hwc.serve.access siblings: `siblings`): a page of one may hold the other's socket, so the playground
switches machines without loading again (web/control/hubswitch.js), at the hub's `port` on the page's own host name. This server
asks each hub's /api/deploy (server to server, no Origin) and says what it heard:
{hubs: [{name, url, port, view, self, up, kind, device, power, sha, uptime_s}]}. A hub that does not answer within TIMEOUT_S is down.

A service's `views` are more segments on the same hub, one per view of its page (`?view=<name>`): the real hub's "both" (user 11-30:
the real machine and its shadow simulator side by side, one console: web/control/compare/twin.js). `self` is the hub's; which view
the tab shows is the page's to tell (web/control/hubswitch.js)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

import aiohttp
from aiohttp import web

SCHEMA = "sp2.hubs/1"
ENDPOINTS = Path(__file__).resolve().parent.parent.parent / "deploy" / "endpoints.json"
TIMEOUT_S = 1.0


def table(path: Path = ENDPOINTS) -> list[dict]:
    """The hubs a page can be (services with a `page`), each followed by its views, in the table's order: [{name, origin, port, url, view}]."""
    ep = json.loads(path.read_text())
    out = []
    for name, s in ep["services"].items():
        if "page" not in s or s.get("host") not in ep["hosts"]:
            continue
        origin = f"http://{ep['hosts'][s['host']]['ip']}:{s['port']}"
        out.append({"name": name, "origin": origin, "port": s["port"], "url": origin + s["page"], "view": None})
        out += [{"name": v, "origin": origin, "port": s["port"], "url": f"{origin}{s['page']}?view={v}", "view": v} for v in s.get("views", [])]
    return out


def siblings(port: int | None, path: Path = ENDPOINTS) -> list[int]:
    """The other hubs' ports when `port` is a hub's: their pages are as its own (hwc.serve.access siblings). None for any other
    server (the dev preview, a scratch port): a hub's page may not take its lease."""
    ports = sorted({r["port"] for r in table(path)})
    return [p for p in ports if p != port] if port in ports else []


async def _probe(session: aiohttp.ClientSession, origin: str) -> dict:
    """What a hub's /api/deploy says now; {up: False} when it does not answer."""
    try:
        async with session.get(origin + "/api/deploy", timeout=aiohttp.ClientTimeout(total=TIMEOUT_S)) as r:
            if r.status != 200:
                return {"up": False, "why": f"HTTP {r.status}"}
            d = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        return {"up": False, "why": type(e).__name__}
    m = d.get("machine") or {}
    return {
        "up": True,
        "kind": m.get("kind"),
        "device": m.get("device"),
        "power": (d.get("power") or {}).get("state"),
        "sha": d.get("sha"),
        "uptime_s": d.get("uptime_s"),
    }


async def hubs(here: str, path: Path = ENDPOINTS) -> dict:
    """Every hub as it answers now; `self`: the one at `here` (the request's host:port)."""
    rows = table(path)
    async with aiohttp.ClientSession() as s:
        probes = await asyncio.gather(*(_probe(s, r["origin"]) for r in rows))
    return {
        "schema": SCHEMA,
        "hubs": [
            {"name": r["name"], "url": r["url"], "port": r["port"], "view": r["view"], "self": r["origin"].endswith("//" + here), **p}
            for r, p in zip(rows, probes, strict=True)
        ],
    }


def handler() -> Callable:
    """The GET /api/hubs handler (host/server.py registers it): the machines' hubs as they answer now."""

    async def serve(request: web.Request) -> web.Response:
        return web.json_response(await hubs(request.host))

    return serve
