"""The host's server: the pages, the live session and the recorded runs. The websocket, the lease, the heartbeat and the
session's life are hw-console's (hwc.serve.app: `make_app(Config(...))`); this module is this machine's part of it.

    uv run python -m host.server [port] [addr] [--machine emu|real:<dev>] [--scale S] [--log PATH]   # dev's port (deploy/endpoints.json) on 127.0.0.1; felix: its Tailscale IP
    uv run python -m host.server --check [--machine …]   # would it serve? (host/tools/preflight.py: no port opened, no session built); exit 1 if not
    SP2_ALLOW=<oscar ip> …                       # (deploy/endpoints.json `allow`) who else may reach it (hwc.serve.access; loopback always)

- web/ as static files (index.html: the real machine's read-only monitor; agent.html: the agent's page; control.html: the operator's; replay.html: recorded
  runs; script.html: the routine planner) and hw-console's browser modules at /hwc/ (the pages' importmap entry "hwc/"), with
  `Cache-Control: no-cache`: the browser revalidates every file (unchanged ones come back as 304), so an
  edited ES module or a rebuilt asset is picked up on reload; large build products under /assets/ gzipped
  (hwc.serve.gzipped: model GLB 37 → 15.8 MB);
- /ws: the machine's session (host/served/reallive.py: the emulated machine's or the real one's), JSON both ways, speaking hwc/1
  (host/served/realframe.py). This process owns its link, never parks; every page sees the same machine, watches, and commands only
  after `claim` (host/served/realcmd.py; the lease: host/session/leasing.py); scripts are clients of it too;
- /api/: the robot's id and hash (the pages' boot), the pages' geometry questions (host/tools/inspect.py: the collision report, a joint turned alone, the heat field),
  answered by space/; the joints at a pose (host/rules/place.py: the pages run no IK, they draw from joints); the agent page's
  simulated runs (host/session/simulate.py: a script on the plant);
- /runs/: the recorded runs (host/served/tape_export.py write_doc writes <runs_dir>/<name>.json and their list, index JSON; core/paths.py; a run is one bundle with its tape and manifest under the tapes dir: host/served/runbundle.py).
Every request, these and the pages' files, is let in by hwc.serve.access first: this computer's, a name it is reached by (not a
DNS-rebound one), an Origin of its own, and a peer on loopback or on the allow-list (SP2_ALLOW).
"""

from __future__ import annotations

import logging
import asyncio
import json
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from host import jsonlog
from host.base import heap
from aiohttp import web
from aiohttp.web_runner import GracefulExit
from hwc.serve import gzipped, qos
from hwc.serve.access import LOCAL, Allow
from hwc.serve.app import HUB, Config, make_app as hwc_app, run_app


from .camera import camproxy
from host.served import playframe
from host.tools import deployinfo, hubs, inspect, latencyinfo, monitorfeed, routetable, runsinfo
from host.session import leasing, machsel, simulate
from host.rules import place, robotjson
from host.contract import verbs
from core import paths
from .served import reallive
from host.rules.opening import Opening
from core.rig import rig_of

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ALLOW_ENV = "SP2_ALLOW"  # who else may reach the server (docs/architecture.md, 主機的存取)
ALLOW_HINT = f"{ALLOW_ENV}: docs/architecture.md, 主機的存取"


def config(spec: machsel.MachineSpec, opening: Opening | None = None) -> Config:
    """hwc.serve's session hooks for the machine (host/served/reallive.py): nothing is kept (the machine is the state), a page is
    read-only until it claims the lease (its kind's policy: verbs.policy_for), and a host that died is not rebuilt by the next page: the server restarts.
    No agent gate: an agent drives the real machine under the lease like a page (user 11-30: the user is told aloud, not asked by a button)."""
    last: list = []

    def build(emit):
        if last and last[0].fatal:
            raise RuntimeError("the host died: restart the server (its drives were told stop)")
        last[:] = [reallive.build(spec, opening or Opening(), emit, cfg.lease)]
        return last[0]

    # max_msg: a legs.start trajectory (60 s at DT 0.005, ~650 kB) is past hwc's 64 KiB default
    cfg = Config(build=build, policy=verbs.policy_for(spec.kind), allow_hint=ALLOW_HINT, max_msg=4 * 2**20)
    cfg.on_page = leasing.on_page(cfg.lease)
    return cfg


FATAL_CODE = 75  # EX_TEMPFAIL: launchd's KeepAlive {SuccessfulExit = false} restarts the server


def fatal_exit(flush_s: float = 0.5) -> None:
    """A fatal real session closed (its drives told stop): the pages are told (flush_s for the loop to send it), then the process
    ends with FATAL_CODE and launchd starts it anew; a new server begins braked (host/link/linksup.py). No restart verb: one mechanism."""
    time.sleep(flush_s)
    os._exit(FATAL_CODE)


log = logging.getLogger(__name__)
SIGNAL_EXIT = 128  # a process ended by signal N exits 128 + N (the shell's convention; the exit-status contract: docs/entrypoints.md)
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)  # SIGHUP ends the server as SIGTERM does
received: list[signal.Signals] = []  # the stop signals this process got, in order


def on_signal(sig: signal.Signals) -> None:
    """The first stop signal ends the server (GracefulExit: run_app closes the session, the drives are told stop). A later one, during
    that close, is only logged: raised again there it would escape run_app and exit 1 silently (the old ambiguous status)."""
    first = not received
    received.append(sig)
    jsonlog.event(
        log, logging.WARNING, "signal_received", f"{sig.name} received{'' if first else ' during shutdown'}", signal=sig.name, number=int(sig), first=first
    )
    if first:
        raise GracefulExit


def serve(app: web.Application, host: str, port: int) -> None:
    """run_app on a loop this process owns, so the stop signals are handled from startup through the close: aiohttp removes its own
    handlers at cleanup (a signal then would end the process unlogged). Exits SIGNAL_EXIT + N when the first stop signal was N."""
    loop = asyncio.new_event_loop()
    for sig in STOP_SIGNALS:
        loop.add_signal_handler(sig, on_signal, sig)
    # no access log: its INFO lines are not failures, and the crash reporter would take them for the signature (#246)
    run_app(app, host=host, port=port, print=None, loop=loop, handle_signals=False, access_log=None)
    if received:
        sys.exit(SIGNAL_EXIT + received[0])


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


async def robot(_request: web.Request) -> web.Response:
    """The robot's id and hash as the host reads rig JSON (host/rules/robotjson.py): what its hello and its runs carry, and what the
    pages compare with (web/shared/boot.js: the replay page warns on a run recorded against another build)."""
    return web.json_response({"id": robotjson.ID, "robot_hash": robotjson.robot_hash(rig_of())})


@dataclass(frozen=True)
class MountCtx:
    """What a mount factory may need: the app, this server's machine (the spec), the rig kind it serves and the runs folder."""

    app: web.Application
    machine: machsel.MachineSpec
    rig_kind: str
    runs: Path


Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
Handlers = dict[tuple[str, str], Handler]  # (path, method) -> the handler a mount gives for that route


def _simulate(c: MountCtx) -> Handlers:
    simulate.add_routes(c.app)  # the simulator's state (its child process, host/session/simulate.py)
    return {
        ("/api/simulate", "GET"): inspect.handler("simulate", lambda a, _body: a[simulate.SIMULATOR].scenarios()),
        ("/api/simulate", "POST"): inspect.handler("simulate", lambda a, body: a[simulate.SIMULATOR].run(body.get("scenario"))),
    }


def _tapes(c: MountCtx) -> Handlers:
    """/tapes/<name>.tape.jsonl.gz: a recorded run's tape (the record: 800 Hz sent and read cranks with their G474 stamps, HEALTH, camera
    frames), read-only, by its record name only (not a folder mount: the tapes folder holds manifests and the trash too) (#416)."""
    from .served import runbundle  # lazy: kept off the import of a server that serves no tapes

    async def tape(req: web.Request) -> web.StreamResponse:
        name = req.match_info["name"]
        if not paths.RECORD_NAME.fullmatch(name):
            raise web.HTTPBadRequest(text=f"tape {name!r}: a recording's name (letters, digits, '_', '.', '-')")
        f = runbundle.tape_file(name)
        if not f.is_file():
            raise web.HTTPNotFound(text=f"no tape {name!r} on this hub")
        return web.FileResponse(f, headers={"Content-Type": "application/gzip"})

    return {("/tapes/{name}.tape.jsonl.gz", "GET"): tape}


def _place(c: MountCtx) -> Handlers:
    place.add_routes(c.app)  # the placer's state
    return {("/api/place", "POST"): inspect.handler("place", lambda a, body: a[place.PLACER].place(body))}


# routetable.ROUTES names each route's mount (Route.mount); make_app registers each mount's rows by their table methods, so a route in
# the table is served and one served is in the table (tests/test_route_mounts.py)
MOUNTS: dict[str, Callable[[MountCtx], Handlers]] = {
    "robot": lambda c: {("/api/robot", "GET"): robot},  # {id, robot_hash}
    "deploy": lambda c: {("/api/deploy", "GET"): deployinfo.handler(c.machine, lambda: c.app[HUB].live, c.rig_kind)},  # what this server is
    "hubs": lambda c: {("/api/hubs", "GET"): hubs.handler()},  # the machines' hubs as they answer now (the page's switcher)
    "monitor": lambda c: {("/ws/monitor", "GET"): monitorfeed.handler()},  # the real hub's frames, one way, for the monitor page (host/tools/monitorfeed.py)
    "runsframes": lambda c: {
        ("/api/runs/{name}/frames", "GET"): playframe.handler(c.machine.kind)
    },  # a run as the frames the Recorder's playback feeds the page (host/served/playframe.py)
    "runsinfo": lambda c: {
        ("/api/runs", "GET"): runsinfo.handler(c.machine.kind)
    },  # this hub's recorded runs, for the routines page's data view (host/tools/runsinfo.py)
    "latency": lambda c: {("/api/latency", "GET"): latencyinfo.handler(lambda: c.app[HUB].live)},  # each stream's arrival latency (host/clock)
    "inspect": lambda c: inspect.handlers(c.app),  # the pages' geometry questions (host/tools/inspect.py)
    "tapes": _tapes,  # /tapes/<name>.tape.jsonl.gz: a run's tape (runs tape NAME --out F)
    "place": _place,  # /api/place: the joints at a pose (host/rules/place.py: the pages run no IK)
    # /api/simulate: the agent page's runs (host/session/simulate.py: in a child process); the simulated hubs serve it, never the real one
    "simulate": _simulate,
    "camera": lambda c: camproxy.handlers(),  # /api/camera/*: camd's status, snap and stream (host/camera/camproxy.py)
}
# a mount that serves a folder (its files are not table rows: the rows name the prefix's routes, host/tools/routetable.py)
STATIC_MOUNTS: dict[str, Callable[[MountCtx], object]] = {
    "runs": lambda c: c.app.router.add_static("/runs/", c.runs)  # /runs/: the recorded runs' folder
}


def _register(app: web.Application, rows: tuple[routetable.Route, ...], handlers: Handlers) -> None:
    """Serves each row's methods with the mount's handler for that path and method. The table's methods and the handlers are one set:
    a method the table declares needs its handler, and a handler the table does not name is an error."""
    adders = {"GET": app.router.add_get, "POST": app.router.add_post}
    want = [(r.path, m) for r in rows for m in r.methods]
    if set(want) != set(handlers):
        raise RuntimeError(f"mount {rows[0].mount!r}: the table declares {want}, the mount gives {sorted(handlers)}")
    for path, method in want:
        adders[method](path, handlers[(path, method)])


def make_app(
    prewarm: bool = False,
    bind: str | None = None,
    allow: str | None = None,
    machine: machsel.MachineSpec | None = None,
    opening: Opening | None = None,
    port: int | None = None,
) -> web.Application:
    """prewarm: build the session at startup (the server's; tests build it on their first page);
    bind: the address it is served on, if not this computer's own (pages reaching it by it drive it too);
    allow: who else may reach it (hwc.serve.access; default SP2_ALLOW; loopback always); on a hub's `port`, the other hubs' pages are as its own (hubs.siblings);
    machine: `emu` (default) or `real:<dev>`: the session is that machine's, opened as `opening` says (host/rules/opening.py)."""
    machine = machine or machsel.MachineSpec()
    allowed = os.environ.get(ALLOW_ENV, "") if allow is None else allow
    app = hwc_app(config(machine, opening), allow=Allow.parse(allowed, bind, ALLOW_HINT, siblings=hubs.siblings(port)), prewarm=prewarm)
    runs = paths.runs_dir()  # read when the app is made (SP2_STATE_DIR), not at import
    runs.mkdir(parents=True, exist_ok=True)
    ctx = MountCtx(app=app, machine=machine, rig_kind=machsel.rig_kind(), runs=runs)
    for name in routetable.mounts(machine.kind):  # the table's order; never beside the real host's tick
        if name in STATIC_MOUNTS:
            STATIC_MOUNTS[name](ctx)
        else:
            _register(app, routetable.rows(machine.kind, name), MOUNTS[name](ctx))
    app.router.add_get("/", index)
    app.router.add_get("/assets/{name:.+}", gzipped.handler(WEB / "assets"))  # large build products, gzipped
    app.router.add_static("/", WEB)
    return app


def main() -> None:
    jsonlog.configure()  # the host's one log format (host/jsonlog.py): every log line from here on is a JSON object on stderr
    check = "--check" in sys.argv  # would this checkout serve? (host/tools/preflight.py; the deploy's step 5) — then exit
    port, host, spec, opening = machsel.server_cli([a for a in sys.argv[1:] if a != "--check"])  # felix's deploy binds its Tailscale address
    if check:
        from host.tools import preflight  # lazy: keeps host.server startup unchanged

        result = preflight.check(spec, camera=opening.camera)  # (the camera spec the hub opens with)
        print(json.dumps(result, indent=1))
        sys.exit(0 if result["ok"] else 1)
    reallive.FATAL_EXIT = fatal_exit
    heap.enable()  # the heap is frozen at the first session's open (host/base/heap.py), never per session (#398)
    qos.interactive()  # the loop that sends the frames, ahead of batch work too
    jsonlog.event(
        logging.getLogger(__name__),
        logging.INFO,
        "serving",
        f"serving {WEB} at http://{host}:{port}/ (control: /control.html, replay: /replay.html, routines: /script.html)",
    )
    serve(make_app(prewarm=True, bind=None if host in LOCAL else host, machine=spec, opening=opening, port=port), host, port)


if __name__ == "__main__":
    main()
