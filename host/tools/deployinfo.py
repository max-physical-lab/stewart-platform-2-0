"""GET /api/deploy (sp2.deploy/1): what this server is — which service, which commit, which machine, its calibration and assets,
where its state lives, and (emu/real) the drives' power. deploy/deploy-felix.sh polls `sha` to know the new one answers;
host/tools/deploygate.py reads `energized` (the one power predicate, `energized()` below) before a real deploy; the pill shows the two hubs' `sha` side by side.

`git` is source.provenance.commit() as it is (`git describe --always --dirty --abbrev=12`, the string the runs carry); with 19 tags
it is not a bare sha, so `sha` (its 12 hex digits) and `dirty` are parsed out of it: compare `sha` with `git rev-parse --short=12`.
The facts are worked out once, on the first request (git and the assets' provenance cost a second or two; a test making apps
never asks). Imports no simulator (tests/test_real_no_sim_imports.py): the heavy readers load inside `facts`."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from collections.abc import Awaitable, Callable

from aiohttp import web

from core import paths
from core.rig import rig_of
from host.rules import robotjson

SCHEMA = "sp2.deploy/1"
DESCRIBE = re.compile(r"(?:g)?([0-9a-f]{12})(-dirty)?$")
SERVICE_ENV = "SP2_SERVICE"  # deploy/sp2-host.sh sets it (sim | real | camd); a hand-started server is `dev`


def parse_describe(text: str | None) -> tuple[str | None, bool]:
    """`git describe --always --dirty --abbrev=12` -> (the commit's 12 hex digits, dirty); (None, False) without one."""
    m = DESCRIBE.search(text or "")
    return (m.group(1), m.group(2) is not None) if m else (None, False)


def describe(spec, rig: str | None = None) -> dict:
    """The machine as the pill and /api/deploy name it: kind, device (real only), rig (`platform` until the crank-level rig is in place)."""
    return {"kind": spec.kind, "device": spec.device, "rig": rig or "platform"}


def calibration(spec) -> dict | None:
    """The real machine's calibration file as it is on disk (path, sha256, rev); None for sim and emu (emu is wired as the plant)."""
    if spec.kind != "real":
        return None
    p = paths.calibration_path()
    try:
        raw = p.read_bytes()
    except OSError:
        return {"path": str(p), "sha256": None, "rev": None}
    try:
        rev = json.loads(raw).get("rev")
    except (ValueError, AttributeError):
        rev = None
    return {"path": str(p), "sha256": hashlib.sha256(raw).hexdigest(), "rev": rev}


def assets() -> dict:
    from source import assetsfresh  # the one freshness judgement (the deploy's and the harvest's)  # lazy: keeps host.server startup unchanged

    try:
        robot_hash = robotjson.robot_hash(rig_of())
    except (OSError, ValueError):
        robot_hash = None
    try:
        stale = assetsfresh.refusals()
    except Exception as e:  # noqa: BLE001 the pill shows it; a crashing judge is reported, not hidden as fresh
        stale = [f"the freshness check does not run: {type(e).__name__}: {e}"]
    return {"robot_hash": robot_hash, "stale": stale}


def facts(spec, rig: str | None = None, started: float | None = None) -> dict:
    """Everything that does not change while the server runs."""
    from source import provenance  # lazy: importing source installs its recorder

    git = provenance.commit()
    sha, dirty = parse_describe(git)
    return {"schema": SCHEMA, "service": os.environ.get(SERVICE_ENV, "dev"), "pid": os.getpid(),
            "started": time.time() if started is None else started, "git": git, "sha": sha, "dirty": dirty, "cwd": str(paths.ROOT),
            "machine": describe(spec, rig), "calibration": calibration(spec), "assets": assets(), "state_dir": str(paths.state_dir())}


DRIVING = ("on", "tripped", "clearing")  # drives that may hold power (a tripped one counts as running: firmware/g474/core/fw_power.c)


def energized(state: str | None, drives) -> bool:
    """Whether the legs may hold power: the one predicate, served as /api/deploy's `energized` and read by the deploy gate and the lane
    watchdog (tools/lanewatch.sh). Unknown counts as energized: any state but off or fault, or any drive that is on, tripped or clearing."""
    return any(d in DRIVING for d in drives) or state not in ("off", "fault")


def power_info(live) -> dict | None:
    """The drives as the machine reports them (emu/real: a RealLive's session); None for the simulated one or before it is built."""
    session = None if live is None else live.session
    if session is None or not hasattr(session, "status"):
        return None
    st = session.status()
    return {"state": st.state, "drives": [str(d) for d in st.drives]}


def handler(spec, live: Callable[[], object], rig: str | None = None) -> Callable[[web.Request], Awaitable[web.Response]]:
    """The GET /api/deploy handler (host/server.py registers it, inside the access guard as every route): `live()` is the hub's session, or None."""
    started = time.time()
    cached: list[dict] = []

    async def serve(_request: web.Request) -> web.Response:
        if not cached:  # git and the provenance read block: off the loop that sends the frames
            cached.append(await asyncio.get_running_loop().run_in_executor(None, facts, spec, rig, started))
        out = {**cached[0], "uptime_s": round(time.time() - started, 1)}
        if (p := power_info(live())) is not None:
            out["power"] = p
            out["energized"] = energized(p["state"], p["drives"])  # absent when the power is not known (no session yet)
        return web.json_response(out)

    return serve
