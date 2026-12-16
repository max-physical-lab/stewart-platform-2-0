"""The HTTP routes' table: what host.client's route commands ask, and where each route is.

A route is a row here. The server mounts by this table (host/server.py make_app: each route's `mount` names
its factory in server.MOUNTS, and make_app calls each factory the table names for the server's kind, once); tests/test_route_mounts.py
catches a route the table names but no mount serves, and a mount the table does not name. `args` use the verb table's types (host/contract/verbs.py
ARG_TYPES); `body` turns a command's arguments into the request: None, a GET; else the POST's JSON body. Static routes (`/`, `/assets/`, web/)
are not commands and are not listed."""

from __future__ import annotations

import json
from urllib.parse import urlencode
from collections.abc import Callable
from dataclasses import dataclass

from host.contract.verbs import ANY_KIND, Arg, args


@dataclass(frozen=True)
class Route:
    path: str  # the URL path; `{name}` filled from the argument of that name
    methods: tuple[str, ...]
    kinds: frozenset[str] = ANY_KIND
    cli: str | None = None
    cli_why: str = ""
    args: tuple[Arg, ...] = ()
    body: Callable[[dict], dict | None] = lambda a: None  # the arguments -> the POST's body (None: a GET)
    mount: str = ""  # the factory that serves it (host/server.py MOUNTS)
    query: tuple[str, ...] = ()  # the arguments sent as the URL's query (a GET's options), each only when given

    def url(self, a: dict) -> str:
        q = urlencode({k: a[k] for k in self.query if a.get(k) is not None})
        return self.path.format(**a) + (f"?{q}" if q else "")


def _json(text: str) -> dict:
    v = json.loads(text)
    if not isinstance(v, dict):
        raise ValueError(f"--body {text!r}: a JSON object")
    return v


def _geom(what: str) -> Route:
    return Route(
        f"/api/{what}",
        ("POST",),
        cli=f"geom {what} --body JSON",
        args=args("body:str"),
        body=lambda a: _json(a["body"]),
        mount="inspect",
    )


def mounts(kind: str) -> tuple[str, ...]:
    """The mount factories a server of this kind needs, in the table's order, each once (host/server.py make_app)."""
    return tuple(dict.fromkeys(r.mount for r in ROUTES if kind in r.kinds and r.mount))


def rows(kind: str, mount: str) -> tuple[Route, ...]:
    """The rows a server of this kind serves through one mount, in the table's order; their `methods` are what the server registers."""
    return tuple(r for r in ROUTES if kind in r.kinds and r.mount == mount)


ROUTES: tuple[Route, ...] = (
    Route("/api/robot", ("GET",), cli="robot", mount="robot"),
    Route("/api/deploy", ("GET",), cli="deploy", mount="deploy"),  # host/tools/deployinfo.py (what this server is)
    Route(
        "/api/hubs", ("GET",), cli="hubs", mount="hubs"
    ),  # host/tools/hubs.py (the machines' hubs, for the page's switcher)
    Route(
        "/ws/monitor",
        ("GET",),
        cli_why="a websocket: the real hub's frames relayed one way to the monitor page, nothing to ask",
        mount="monitor",
    ),
    Route(
        "/api/latency", ("GET",), cli="latency", mount="latency"
    ),  # host/tools/latencyinfo.py (each stream's arrival latency)
    Route("/api/inspect", ("GET",), cli="geom inspect", mount="inspect"),
    *(_geom(w) for w in ("report", "joint", "heat")),
    Route(
        "/api/place",
        ("POST",),
        cli="place --pose x,y,z,r,p,w",
        args=args("pose:pose"),
        body=lambda a: {"pose": a["pose"]},
        mount="place",
    ),
    Route(
        "/api/simulate",
        ("GET", "POST"),
        cli="simulate [SCENARIO]",
        args=args("scenario?:str@"),
        body=lambda a: None if a.get("scenario") is None else {"scenario": a["scenario"]},
        mount="simulate",
    ),
    Route(
        "/api/runs",
        ("GET",),
        cli_why="the routines page's data view reads each hub's catalogue over HTTP (the `runs list` verb is the same data over the socket, one listing: runbundle.listing)",
        mount="runsinfo",
    ),
    Route(
        "/api/runs/{name}/frames",
        ("GET",),
        cli="runs frames NAME [--t T] [--t0 A] [--t1 B] [--full|--no-full] [--out F]",
        args=args("name:str@ t?:num t0?:num t1?:num full?:bool out?:str"),
        query=("t", "t0", "t1"),
        mount="runsframes",
    ),  # the frames the Recorder's playback shows (host/served/playframe.py): the run at --t, or the frames of [t0, t1] (default: the whole run); another machine's run is refused
    Route(
        "/runs/index.json",
        ("GET",),
        cli_why="hwc's replay page's own list (the documents it parses); the recorded runs are `runs list`, one listing",
        mount="runs",
    ),
    Route("/runs/{name}.json", ("GET",), cli="runs get NAME [--out F]", args=args("name:str@ out?:str"), mount="runs"),
    Route("/tapes/{name}", ("GET",), cli="runs tape NAME --out F", args=args("name:str@ out:str"), mount="tapes"),
    *(
        Route(
            p,
            ("GET",),
            cli_why="camd, proxied by the hub: a page's and the calibration's read, not a command",
            mount="camera",
        )
        for p in ("/api/camera/status", "/api/camera/snap", "/api/camera/stream")
    ),
)
