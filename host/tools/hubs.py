"""GET /api/hubs (sp2.hubs/1): the machines a person can switch the playground between — one hub per machine (the sim's, the real one's:
deploy/endpoints.json services with a `page`) — each as it answers now, for the page's switcher (web/control/hubswitch.js). The machinery
(the table of hubs, their siblings, the probe of each /api/deploy, `self`) is hw-console's, hwc/serve/hubs.py; this module reads this repo's
table. Each hub is the others' sibling (hwc.serve.access siblings): host/server.py make_app passes `siblings(port)` to the access guard."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from hwc.serve import hubs as hwc_hubs

__all__ = ["ENDPOINTS", "SCHEMA", "handler", "hubs", "siblings", "table"]

SCHEMA = "sp2.hubs/1"
ENDPOINTS = Path(__file__).resolve().parent.parent.parent / "deploy" / "endpoints.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text())


def table(path: Path = ENDPOINTS) -> list[dict]:
    """The hubs a page can be (services with a `page`), in the table's order: [{name, origin, port, url}]."""
    return hwc_hubs.table(_read(path))


def siblings(port: int | None, path: Path = ENDPOINTS) -> list[int]:
    """The other hubs' ports when `port` is a hub's (their pages are as its own); [] for any other server (the dev preview, a scratch port)."""
    return hwc_hubs.siblings(_read(path), port)


async def hubs(here: str, path: Path = ENDPOINTS) -> dict:
    """Every hub as it answers now; `self`: the one at `here` (the request's host:port)."""
    return await hwc_hubs.hubs(_read(path), here, SCHEMA)


def handler() -> Callable:
    """The GET /api/hubs handler (host/server.py registers it): the machines' hubs as they answer now."""
    return hwc_hubs.handler(lambda: _read(ENDPOINTS), SCHEMA)
