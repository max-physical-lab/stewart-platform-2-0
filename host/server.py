"""The host's server: the pages, the live session and the recorded runs. The websocket, the lease, the heartbeat and the
session's life are hw-console's (hwc.serve.app: `make_app(Config(...))`); this module is this machine's part of it.

    uv run python -m host.server [port] [addr] [--machine emu|real:<dev>] [--scale S] [--log PATH]   # dev's port (deploy/ops.json) on 127.0.0.1; felix: its Tailscale IP
    uv run python -m host.server --check [--machine …]   # would it serve? (host/tools/preflight.py: no port opened, no session built); exit 1 if not

- web/ as static files (web/control.html: the operator's page, where / leads; agent.html: the agent's page; replay.html: recorded
  runs; script.html: the routine planner) and hw-console's browser modules at /hwc/ (the pages' importmap entry "hwc/"), with
  `Cache-Control: no-cache`: the browser revalidates every file (unchanged ones come back as 304), so an
  edited ES module or a rebuilt asset is picked up on reload; large build products under /assets/ gzipped
  (hwc.serve.gzipped: model GLB 37 → 15.8 MB);
- /ws: the machine's session (host/served/reallive.py: the emulated machine's or the real one's), JSON both ways, speaking hwc/1
  (host/served/realframe.py). This process owns its link, never parks; every page sees the same machine, watches, and commands only
  after `claim` (host/served/realcmd.py; the lease: hwc.serve.control); scripts are clients of it too;
- /api/: the robot's id and hash (the pages' boot), the pages' geometry questions (host/tools/inspect.py: the collision report, a joint turned alone),
  answered by space/; the joints at a pose (host/rules/place.py: the pages run no IK, they draw from joints); a routine's
  predicted tracking (host/routines/predict.py: its run on a simulated machine);
- /runs/: the recorded runs (host/served/tape_export.py write_doc writes <runs_dir>/<name>.json and their list, index JSON; core/paths.py; a run is one bundle with its tape and manifest under the tapes dir: host/served/runbundle.py).
Every request, these and the pages' files, is let in by hwc.serve.access first: this computer's, a name it is reached by (not a
DNS-rebound one), an Origin of its own, and a peer on loopback or on this release's deploy/ops.json `allow`.
"""

from __future__ import annotations

from host.session.policy import new_lease
import asyncio
import faulthandler
import logging
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from hwc.serve.verbs import REAL
from hwc.ops import endpoints, jsonlog
from hwc.ops.config import load_ops
from host.base import heap
from host.base.buildid import BUILD
from aiohttp import web
from hwc.serve import gzipped
from hwc.serve.machine.config import session_config
from hwc.serve.pages import add_pages
from hwc.serve.routes import Handlers, serve_table
from hwc.serve.access import LOCAL, Allow
from hwc.serve import lifecycle
from hwc.serve.app import HUB, Config, make_app as hwc_app


from .camera import camproxy
from host.served import playframe, runbundle
from host.served.runlocations import RunLocations
from host.tools import deployinfo, hubs, inspect, latencyinfo, routetable, runsinfo
from host.routines import predict
from host.rtclient import env as rtenv
from host.session import machsel, simulate
from host.rules import place, robotjson
from host.contract.verbtable import VERBS as verbs
from core import paths, stateformat, threadqos
from .served import reallive
from host.rules.opening import Opening
from core.rig import rig_of
from source import renewal

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ALLOW_HINT = "deploy/ops.json `allow`: docs/architecture.md, 主機的存取"
# a cold build takes about 55 s on felix and a switch is rolled back at 90 s: one still building by then prints its own stacks first (#2280)
BUILD_STACKS_S = 75.0


def config(spec: machsel.MachineSpec, opening: Opening | None = None) -> Config:
    """hwc.serve's session hooks for the machine (host/served/reallive.py): nothing is kept (the machine is the state), a page is
    read-only until it claims the lease (its kind's policy: verbs.policy_for), and a host that died is not rebuilt by the next page: the server restarts.
    No agent gate: an agent drives the real machine under the lease like a page (user 11-30: the user is told aloud, not asked by a button)."""
    # max_msg: a legs.start trajectory (60 s at DT 0.005, ~650 kB) is past hwc's 64 KiB default
    lease = new_lease(verbs.policy_for(spec.kind), kind=spec.kind)

    def build(emit):
        faulthandler.dump_traceback_later(BUILD_STACKS_S, file=sys.stderr)
        try:
            return reallive.build(spec, opening or Opening(), emit, lease)
        finally:
            faulthandler.cancel_dump_traceback_later()

    return session_config(
        build,
        lease=lease,
        allow_hint=ALLOW_HINT,
        max_msg=4 * 2**20,
    )


async def robot(_request: web.Request) -> web.Response:
    """The robot's id and hash as the host reads rig JSON (host/rules/robotjson.py): what its hello and its runs carry, and what the
    pages compare with (web/shared/boot.js: the replay page warns on a run recorded against another build)."""
    return web.json_response({"id": robotjson.ID, "robot_hash": robotjson.robot_hash(rig_of())})


@dataclass(frozen=True)
class MountCtx:
    """What a mount factory may need: the app, this server's machine (the spec), the rig kind it serves and the runs folder."""

    app: web.Application
    machine: machsel.MachineSpec
    runs: Path
    prewarm: bool = False  # the server's own run (not a test's app): what a mount reads once is read at startup


def _simulate(c: MountCtx) -> Handlers:
    simulate.add_routes(
        c.app, predict.simulator(c.machine.kind == REAL)
    )  # the simulator's state (its child process, host/session/simulate.py)
    return {
        ("/api/simulate", "POST"): inspect.handler(
            "simulate", lambda a, body: predict.post(a[simulate.SIMULATOR], body)
        ),
    }


def _tapes(c: MountCtx) -> Handlers:
    """/tapes/<name>: a recorded run's tape (the record: 800 Hz sent and read cranks with their G474 stamps, HEALTH, camera
    frames), read-only, by its record name only (not a folder mount: the tapes folder holds manifests and the trash too) (#416)."""

    async def tape(req: web.Request) -> web.StreamResponse:
        name = req.match_info["name"]
        if not paths.RECORD_NAME.fullmatch(name):
            raise web.HTTPBadRequest(text=f"tape {name!r}: a recording's name (letters, digits, '_', '.', '-')")
        f = await asyncio.to_thread(runbundle.tape_file, name)
        if not f.is_file():
            raise web.HTTPNotFound(text=f"no tape {name!r} on this hub")
        return web.FileResponse(
            f, headers={"Content-Type": "application/gzip" if f.suffix == ".gz" else "application/octet-stream"}
        )

    return {("/tapes/{name}", "GET"): tape}


def _place(c: MountCtx) -> Handlers:
    place.add_routes(c.app)  # the placer's state
    return {("/api/place", "POST"): inspect.handler("place", lambda a, body: a[place.PLACER].place(body))}


# routetable.ROUTES names each route's mount (Route.mount); hwc.serve.routes serve_table registers them (tests/test_route_mounts.py)
MOUNTS: dict[str, Callable[[MountCtx], Handlers]] = {
    "robot": lambda c: {("/api/robot", "GET"): robot},  # {id, robot_hash}
    "deploy": lambda c: {
        ("/api/deploy", "GET"): deployinfo.handler(c.machine, lambda: c.app[HUB].live, c.app, warm=c.prewarm)
    },  # what this server is
    "hubs": lambda c: {
        ("/api/hubs", "GET"): hubs.handler()
    },  # the machines' hubs as they answer now (the page's switcher)
    "runsframes": lambda c: {
        ("/api/runs/{name}/frames", "GET"): playframe.handler(c.machine.kind)
    },  # a run as the frames the Recorder's playback feeds the page (host/served/playframe.py)
    "runsinfo": lambda c: {
        ("/api/runs", "GET"): runsinfo.handler(c.machine.kind)
    },  # this hub's recorded runs, for the routines page's data view (host/tools/runsinfo.py)
    "latency": lambda c: {
        ("/api/latency", "GET"): latencyinfo.handler(lambda: c.app[HUB].live)
    },  # each stream's arrival latency (host/clock)
    "inspect": lambda c: inspect.handlers(c.app),  # the pages' geometry questions (host/tools/inspect.py)
    "tapes": _tapes,  # /tapes/<name>: a run's tape (runs tape NAME --out F)
    "place": _place,  # /api/place: the joints at a pose (host/rules/place.py: the pages run no IK)
    # /api/simulate: `routines compile`'s prediction, in a child process (host/routines/predict.py, host/session/simulate.py)
    "simulate": _simulate,
    "camera": lambda c: camproxy.handlers(),  # /api/camera/*: camd's status, snap and stream (host/camera/camproxy.py)
}


def _runs(c: MountCtx):
    """Resolve retained files on request so a drive mounted after startup needs no server restart."""

    @lru_cache(maxsize=2)
    def compressed(folder: Path):
        return gzipped.handler(folder, keep=2)

    async def get(request: web.Request) -> web.StreamResponse:
        filename = request.match_info["name"]
        if filename == "index.json":
            return web.json_response(await asyncio.to_thread(runbundle.replay_index, c.runs))
        if not filename.endswith(".json") or Path(filename).name != filename:
            raise web.HTTPNotFound()
        doc = await asyncio.to_thread(RunLocations(c.runs.parent).find, c.runs / filename)
        return await compressed(doc.parent)(request)

    return c.app.router.add_get("/runs/{name:.+}", get)


# a mount that serves a folder (its files are not table rows: the rows name the prefix's routes, host/tools/routetable.py)
STATIC_MOUNTS: dict[str, Callable[[MountCtx], object]] = {
    "runs": _runs,
}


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
    allow: who else may reach it (hwc.serve.access; default deploy/ops.json `allow`; loopback always); on a hub's `port`, the other hubs' pages are as its own (hubs.siblings);
    machine: `emu` (default) or `real:<dev>`: the session is that machine's, opened as `opening` says (host/rules/opening.py)."""
    machine = machine or machsel.MachineSpec()
    allowed = endpoints.allow(load_ops(hubs.ENDPOINTS)) if allow is None else allow
    sibs = hubs.siblings(port)
    app = hwc_app(
        config(machine, opening), allow=Allow.parse(allowed, bind, ALLOW_HINT, siblings=sibs), prewarm=prewarm
    )
    runs = paths.runs_dir()  # read when the app is made (SP2_STATE_DIR), not at import
    runs.mkdir(parents=True, exist_ok=True)
    ctx = MountCtx(app=app, machine=machine, runs=runs, prewarm=prewarm)
    serve_table(app, routetable.ROUTES, machine.kind, ctx, MOUNTS, STATIC_MOUNTS)
    add_pages(app, WEB, home="/control.html", build=BUILD, ops=hubs.ops())
    return app


def main() -> None:
    lifecycle.spawn_skips_main()  # first: a child spawned from here on imports its own target, not this module
    jsonlog.configure()  # the host's one log format (hwc.ops.jsonlog): every log line from here on is a JSON object on stderr
    check = (
        "--check" in sys.argv
    )  # would this checkout serve? (host/tools/preflight.py; the deploy's step 5) — then exit
    port, host, spec, opening = machsel.server_cli(
        [a for a in sys.argv[1:] if a != "--check"]
    )  # felix's deploy binds its Tailscale address
    renewal.allow_stale(spec.kind)  # a SIM runs on the previous tables while they are measured again
    # #1303: the rtcore daemon is the only runner. A hub with no daemon refuses to start and prints the fix (E3); the status reports the same choice
    rtenv.start()  # the one resolution of this hub's daemon: its status and facts read this record (#1383)
    runner, daemon = rtenv.runner(spec.kind)
    level = logging.INFO if runner == "rtcore" else logging.ERROR
    jsonlog.event(
        logging.getLogger(__name__),
        level,
        "runner",
        f"runner {runner} (daemon {daemon or '-'}): {rtenv.runner_reason(spec.kind)}",
    )
    if runner != "rtcore":
        print(rtenv.real_refusal() or rtenv.runner_reason(spec.kind), file=sys.stderr)
        sys.exit(2)
    # before any thread starts: a hub's threads take the higher class (a GIL holder is not queued behind other work, #1111)
    threadqos.install()
    if check:
        from host.tools import preflight  # lazy: keeps host.server startup unchanged

        result = preflight.check(spec, camera=opening.camera)  # (the camera spec the hub opens with)
        print(json.dumps(result, indent=1))
        sys.exit(0 if result["ok"] else 1)
    stateformat.mark()  # before anything of this version is written there
    reallive.FATAL_EXIT = lifecycle.fatal_exit
    heap.enable()  # the heap is frozen at the first session's open (host/base/heap.py), never per session (#398)
    # a thread out of its pause gets the interpreter within 0.1 ms, not Python's 5: the one that sends a balance its targets shares it with a dozen (#2061)
    sys.setswitchinterval(1e-4)
    jsonlog.event(
        logging.getLogger(__name__),
        logging.INFO,
        "serving",
        f"serving {WEB} at http://{host}:{port}/ (control: /control.html, replay: /replay.html, routines: /script.html)",
    )
    lifecycle.serve_with_signals(
        make_app(prewarm=True, bind=None if host in LOCAL else host, machine=spec, opening=opening, port=port),
        host,
        port,
    )


if __name__ == "__main__":
    main()
