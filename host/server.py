"""The host's server: the pages, the live session and the recorded runs. The websocket, the lease, the heartbeat and the
session's life are hw-console's (hwc.serve.app: `make_app(Config(...))`); this module is this machine's part of it.

    uv run python -m host.server [port] [addr] [--machine sim|real:<dev>|emu] [--scale S] [--log PATH]   # 8710 on 127.0.0.1; felix: its Tailscale IP
    uv run python -m host.server --check [--machine …]   # would it serve? (host/preflight.py: no port opened, no session built); exit 1 if not
    SP2_ALLOW=<oscar ip> …                       # (deploy/endpoints.json `allow`) who else may reach it (hwc.serve.access; loopback always)

- web/ as static files (index.html: the agent's page; control.html: the operator's; replay.html: recorded
  runs) and hw-console's browser modules at /hwc/ (the pages' importmap entry "hwc/"), with
  `Cache-Control: no-cache`: the browser revalidates every file (unchanged ones come back as 304), so an
  edited ES module or a rebuilt asset is picked up on reload; large build products under /assets/ gzipped
  (hwc.serve.gzipped: model.glb 37 → 15.8 MB);
- /ws: the live session (host/live.py), JSON both ways, speaking hwc/1 (host/report.py). It is built when the server starts
  (a cold build takes 5–20 s: host/warming.py) and parks while no page is connected or the user paused it; parked or
  stopped, it is written to disk and a restarted server goes on from it (host/snapshot.py: same code and assets only, else
  a cold build); every page sees the same machine. The commands' queue and the lease know this machine's vocabulary from
  host/policy.py. With `--machine emu|real:<dev>` the session is the real machine's (host/served/reallive.py): this process owns its link,
  never parks, pages watch and a page commands only after `claim` (host/served/realcmd.py); scripts are clients of it too;
- /api/: the robot's id and hash (the pages' boot), the pages' geometry questions (host/inspect.py: the collision report, a joint turned alone, the heat field),
  answered by space/; the joints at a pose (host/place.py: the pages run no IK, they draw from joints); the agent page's
  simulated runs (host/simulate.py: a script on the plant);
- /runs/: the recorded runs (host/record.py writes <runs_dir>/<name>.json and their list, index.json; core/paths.py).
Every request, these and the pages' files, is let in by hwc.serve.access first: this computer's, a name it is reached by (not a
DNS-rebound one), an Origin of its own, and a peer on loopback or on the allow-list (SP2_ALLOW).
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from aiohttp import web
from aiohttp.web_runner import GracefulExit
from hwc.serve import gzipped, qos
from hwc.serve.access import LOCAL
from hwc.serve.app import HUB, Config, Hub, make_app as hwc_app, run_app

from plant.plant import ASSETS

from .camera import camproxy
from . import deployinfo, hubs, inspect, leasing, machsel, place, robotjson, routetable, simulate, snapshot, verbs, warming
from core import paths
from .served import reallive
from .live import Live
from .opening import Opening
from .policy import POLICY

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
ALLOW_ENV = "SP2_ALLOW"  # who else may reach the server (docs/architecture.md, 主機的存取)
ALLOW_HINT = f"{ALLOW_ENV}: docs/architecture.md, 主機的存取"


def config(keep: Path | None = None) -> Config:
    """hwc.serve's session hooks for this machine: built by host/warming.py, kept across restarts at `keep` (host/snapshot.py)."""
    cfg = Config(build=lambda emit: _with_lease(warming.build(keep, emit), cfg.lease),
                 keep=None if keep is None else lambda live: snapshot.keep(live, keep),
                 discard=None if keep is None else lambda: snapshot.discard(keep),
                 policy=POLICY, allow_hint=ALLOW_HINT)
    cfg.on_page = leasing.on_page(cfg.lease)  # who each connection is (gui or agent: host/leasing.py)
    return cfg


def _with_lease(live: Live, lease) -> Live:
    """The session, built or restored, reads the hub's lease (host/leasing.py: its admit leads by it, its frames show it)."""
    live.lease = lease
    return live


def real_config(spec: machsel.MachineSpec, opening: Opening | None = None) -> Config:
    """The same hooks for the real (or emulated) machine (host/served/reallive.py): nothing is kept (the machine is the state), a page is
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


FATAL_CODE = 75  # EX_TEMPFAIL: launchd's KeepAlive {SuccessfulExit = false} restarts the server (13 §A6)


def fatal_exit(flush_s: float = 0.5) -> None:
    """A fatal real session closed (its drives told stop): the pages are told (flush_s for the loop to send it), then the process
    ends with FATAL_CODE and launchd starts it anew; a new server begins braked (host/link/linksup.py). No restart verb: one mechanism."""
    time.sleep(flush_s)
    os._exit(FATAL_CODE)


def hub(keep: Path | None = None) -> Hub:
    """The live session and the pages watching it, without a server (tests)."""
    return Hub(config(keep))


async def _hangup(app: web.Application) -> None:
    """SIGHUP ends the server as SIGTERM does (aiohttp handles only SIGINT and SIGTERM): the session closes, the drives are told stop."""
    def graceful() -> None:
        raise GracefulExit
    asyncio.get_running_loop().add_signal_handler(signal.SIGHUP, graceful)


async def index(_request: web.Request) -> web.FileResponse:
    return web.FileResponse(WEB / "index.html")


async def robot(_request: web.Request) -> web.Response:
    """The robot's id and hash as the host reads rig.json (host/robotjson.py): what its hello and its runs carry, and what the
    pages compare with (web/shared/boot.js: the replay page warns on a run recorded against another build)."""
    rig = json.loads((ASSETS / "rig.json").read_text())
    return web.json_response({"id": robotjson.ID, "robot_hash": robotjson.robot_hash(rig)})


@dataclass(frozen=True)
class MountCtx:
    """What a mount factory may need: the app, this server's machine (the spec; the default one's), the rig kind it reads (real only) and the
    runs folder."""

    app: web.Application
    machine: machsel.MachineSpec
    rig_kind: str | None
    runs: Path


# routetable.ROUTES names each route's mount (Route.mount); make_app mounts by iterating the table, so a route in the table is served
# and one served is in the table (tests/test_route_mounts.py)
MOUNTS: dict[str, Callable[[MountCtx], object]] = {
    "robot": lambda c: c.app.router.add_get("/api/robot", robot),  # {id, robot_hash}
    "deploy": lambda c: deployinfo.add_routes(c.app, c.machine, lambda: c.app[HUB].live, c.rig_kind),  # /api/deploy: what this server is
    "hubs": lambda c: hubs.add_routes(c.app),  # /api/hubs: the machines' hubs as they answer now (the page's switcher)
    "inspect": lambda c: inspect.add_routes(c.app),  # /api/: the pages' geometry questions (host/inspect.py)
    "place": lambda c: place.add_routes(c.app),  # /api/place: the joints at a pose (host/place.py: the pages run no IK)
    # /api/simulate: the agent page's runs (host/simulate.py: in a child process); the simulated hubs serve it, never the real one (00-R9)
    "simulate": lambda c: simulate.add_routes(c.app),
    "runs": lambda c: c.app.router.add_static("/runs/", c.runs),
    "camera": lambda c: camproxy.add_routes(c.app),  # /api/camera/*: camd's status, snap and stream (06 §6.5; host/camera/camproxy.py)
}


def make_app(prewarm: bool = False, bind: str | None = None, keep: Path | None = None,
             allow: str | None = None, machine: machsel.MachineSpec | None = None, opening: Opening | None = None) -> web.Application:
    """prewarm: build the live session at startup (the server's; tests build it on their first page);
    bind: the address it is served on, if not this computer's own (pages reaching it by it drive it too);
    keep: where the session is kept across restarts (the server's: host/snapshot.py PATH; tests: none);
    allow: who else may reach it (hwc.serve.access; default SP2_ALLOW; loopback always);
    machine: `emu` or `real:<dev>` (default: the simulated one): the session is that machine's, opened as `opening` says (host/opening.py)."""
    real = machine is not None and machine.kind != "sim"
    app = hwc_app(real_config(machine, opening) if machine is not None and real else config(keep), allow=os.environ.get(ALLOW_ENV, "") if allow is None else allow, bind=bind, prewarm=prewarm)
    if real:
        app.on_startup.append(_hangup)
    runs = paths.runs_dir()  # read when the app is made (SP2_STATE_DIR), not at import
    runs.mkdir(parents=True, exist_ok=True)
    ctx = MountCtx(app=app, machine=machine or machsel.MachineSpec(), rig_kind=machsel.rig_kind() if real else None, runs=runs)
    for name in routetable.mounts(machine.kind if machine is not None else "sim"):  # the table's order; never beside the real host's tick (00-R9)
        MOUNTS[name](ctx)
    app.router.add_get("/", index)
    app.router.add_get("/assets/{name:.+}", gzipped.handler(WEB / "assets"))  # large build products, gzipped
    app.router.add_static("/", WEB)
    return app


def main() -> None:
    check = "--check" in sys.argv  # would this checkout serve? (host/preflight.py; the deploy's step 5) — then exit
    port, host, spec, opening = machsel.server_cli([a for a in sys.argv[1:] if a != "--check"])  # felix's deploy binds its Tailscale address
    if spec.kind == "sim":
        Live.use_camera(opening.camera)  # sim (default) | usb:<index> | video:<file> | camd (vision/cli.py)
    if check:
        from . import preflight
        result = preflight.check(spec)
        print(json.dumps(result, indent=1))
        sys.exit(0 if result["ok"] else 1)
    real = spec.kind != "sim"  # the machine's session (host/served/reallive.py): the pages watch it, the lease says who commands it
    if real:
        reallive.FATAL_EXIT = fatal_exit
    qos.interactive()  # the loop that sends the frames, ahead of batch work too
    print(f"serving {WEB} at http://{host}:{port}/ (control: /control.html, replay: /replay.html)", flush=True)
    run_app(make_app(prewarm=True, bind=None if host in LOCAL else host, keep=None if real else snapshot.PATH, machine=spec,
                     opening=opening), host=host, port=port, print=None)


if __name__ == "__main__":
    main()
