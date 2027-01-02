"""GET /api/hubs (sp2.hubs/1): the machines a person can switch the playground between — one hub per machine (the sim's, the real one's:
deploy/ops.json services with a `page`) — each as it answers now, for the page's switcher (web/control/hubswitch.js). The machinery
(the table of hubs, their siblings, the probe of each /api/deploy, `self`) is hw-console's, hwc/serve/hubs.py; this module reads this repo's
table. Each hub is the others' sibling (hwc.serve.access siblings): host/server.py make_app passes `siblings(port)` to the access guard."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
from hwc.serve import hubs as hwc_hubs

__all__ = ["ENDPOINTS", "SCHEMA", "handler", "hubs", "machine_of", "ops", "siblings", "table", "with_runners"]

SCHEMA = "sp2.hubs/1"
ENDPOINTS = Path(__file__).resolve().parent.parent.parent / "deploy" / "ops.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def ops(path: Path = ENDPOINTS) -> dict:
    """This repo's machine table (deploy/ops.json)."""
    return _read(path)


def table(path: Path = ENDPOINTS) -> list[dict]:
    """The hubs a page can be (services with a `page`), in the table's order: [{name, origin, port, url}]."""
    return hwc_hubs.table(_read(path))


def siblings(port: int | None, path: Path = ENDPOINTS) -> list[int]:
    """The other hubs' ports when `port` is a hub's (their pages are as its own); [] for any other server (the dev preview, a scratch port)."""
    return hwc_hubs.siblings(_read(path), port)


async def hubs(here: str, path: Path = ENDPOINTS) -> dict:
    """Every hub as it answers now; `self`: the one at `here` (the request's host:port)."""
    return await hwc_hubs.hubs(_read(path), here, SCHEMA)


async def machine_of(session: aiohttp.ClientSession, origin: str) -> dict[str, Any]:
    """The runner and daemon key a hub's /api/deploy serves; {} when it does not answer (hwc's probe keeps only its fixed fields)."""
    try:
        async with session.get(origin + "/api/deploy", timeout=aiohttp.ClientTimeout(total=2.0)) as r:
            if r.status != 200:
                return {}
            d: dict[str, Any] = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
        return {}
    return {"runner": d.get("runner"), "daemon": d.get("daemon")}


async def with_runners(body: dict[str, Any], path: Path = ENDPOINTS) -> dict[str, Any]:
    """Each hub of `body` with `runner` (rtcore | rtcore-missing | python) and `daemon` (its cache key) as the hub itself reports them (#1285):
    what runs, so a Python runner is visible where a daemon was expected. null for a hub that is down."""
    rows = table(path)
    async with aiohttp.ClientSession() as s:
        machines = await asyncio.gather(*(machine_of(s, r["origin"]) for r in rows))
    for h, m in zip(body["hubs"], machines, strict=True):
        h["runner"] = m.get("runner") if h.get("up") else None
        h["daemon"] = m.get("daemon") if h.get("up") else None
    return body


def handler() -> Callable:
    """The GET /api/hubs handler (host/server.py registers it): the machines' hubs as they answer now, each with its runner."""

    async def serve(request: web.Request) -> web.Response:
        return web.json_response(await with_runners(await hubs(request.host)))

    return serve
