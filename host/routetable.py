"""The HTTP routes' table (docs/unify-plan/12-verb-catalog.md §4): what host.client's route commands ask, and where each route is.

A route is a row here and in 12, in the same commit (the server mounts them: host/server.py make_app). `args` use the verb table's
types (host/verbs.py ARG_TYPES); `body` turns a command's arguments into the request: None, a GET; else the POST's JSON body.
Static routes (`/`, `/assets/`, web/) are not commands and are not listed."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass

from .verbs import ALL, SIM, Arg, args


@dataclass(frozen=True)
class Route:
    path: str  # the URL path; `{name}` filled from the argument of that name
    methods: tuple[str, ...]
    kinds: frozenset[str] = ALL
    cli: str | None = None
    cli_why: str = ""
    args: tuple[Arg, ...] = ()
    body: Callable[[dict], dict | None] = lambda a: None  # the arguments -> the POST's body (None: a GET)
    owner: str = "existing"

    def url(self, a: dict) -> str:
        return self.path.format(**a)


def _json(text: str) -> dict:
    v = json.loads(text)
    if not isinstance(v, dict):
        raise ValueError(f"--body {text!r}: a JSON object")
    return v


def _geom(what: str) -> Route:
    return Route(f"/api/{what}", ("POST",), cli=f"geom {what} --body JSON", args=args("body:str"), body=lambda a: _json(a["body"]),
                 owner="P1.3 (CLI)")


def mounted(path: str, kind: str) -> bool:
    """Whether the server of this kind serves `path` (host/server.py make_app mounts by this)."""
    return any(r.path == path and kind in r.kinds for r in ROUTES)


ROUTES: tuple[Route, ...] = (
    Route("/api/robot", ("GET",), cli="robot"),
    Route("/api/deploy", ("GET",), cli="deploy", owner="P4.2a"),  # host/deployinfo.py mounts it (what this server is)
    Route("/api/hubs", ("GET",), cli="hubs"),  # host/hubs.py mounts it (the machines' hubs, for the page's switcher)
    Route("/api/inspect", ("GET",), cli="geom inspect", owner="P1.3 (CLI)"),
    *(_geom(w) for w in ("report", "joint", "heat")),
    Route("/api/place", ("POST",), cli="place --pose x,y,z,r,p,w", args=args("pose:pose"), body=lambda a: {"pose": a["pose"]},
          owner="P1.3 (CLI)"),
    Route("/api/simulate", ("GET", "POST"), kinds=frozenset({SIM}), cli="simulate [SCENARIO]", args=args("scenario?:str@"),
          body=lambda a: None if a.get("scenario") is None else {"scenario": a["scenario"]}, owner="P1.5b (sim only)"),
    Route("/runs/index.json", ("GET",), cli="runs ls", owner="P1.3 (CLI)"),
    Route("/runs/{name}.json", ("GET",), cli="runs get NAME [--out F]", args=args("name:str@ out?:str"), owner="P1.3 (CLI)"),
    *(Route(p, ("GET",), cli_why="camd, proxied by the hub (06 §6.5): a page's and the calibration's read, not a command",
            owner="P3.2b") for p in ("/api/camera/status", "/api/camera/snap", "/api/camera/stream")),
)
