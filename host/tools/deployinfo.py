"""GET /api/deploy (sp2.deploy/1): what this server is — which service, which commit, which machine, its calibration and assets, where its state
lives, and (emu/real) the drives' power. The machinery (the facts read once off the loop, `sha` and `dirty` parsed from the describe string,
`power` with the one `energized` predicate) is hw-console's, hwc/serve/deployinfo.py; this module keeps what is Stewart's: the machine, the real
machine's calibration file, the assets' freshness, and the power as a RealLive's session reports it.

deploy/deploy-felix.sh polls `sha` to know the new one answers; host/tools/deploygate.py reads `energized` before a real deploy; the pill shows
the two hubs' `sha` side by side. Imports no simulator (tests/test_real_no_sim_imports.py): the heavy readers load inside `extra_facts`."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable

from aiohttp import web
from hwc.serve import deployinfo as hwc_deployinfo

from core import paths
from core.rig import rig_of
from host.base.rigdata import PLATFORM
from host.rules import robotjson
from host.session import leasing
from host.tools import footprint, hubs

__all__ = ["DRIVING", "SCHEMA", "SERVICE_ENV", "assets", "calibration", "describe", "energized", "extra_facts", "handler", "power_info"]

SCHEMA = "sp2.deploy/1"
SERVICE_ENV = "SP2_SERVICE"  # deploy/sp2-host.sh sets it (sim | real | camd); a hand-started server is `dev`
DRIVING = hwc_deployinfo.DRIVING
energized = hwc_deployinfo.energized  # the one power predicate (hwc/serve/deployinfo.py): served, and read by the deploy gate and tools/lanewatch.sh


def describe(spec, rig: str | None = None) -> dict:
    """The machine as the pill and /api/deploy name it: kind, device (real only), rig (`platform` until the crank-level rig is in place)."""
    return {"kind": spec.kind, "device": spec.device, "rig": rig or PLATFORM}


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
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        RuntimeError,
    ):  # (a rig JSON an older build wrote lacks today's keys: zero_placement_of raises RuntimeError (#810); `stale` says so)
        robot_hash = None
    try:
        stale = assetsfresh.refusals()
    except Exception as e:  # noqa: BLE001 the pill shows it; a crashing judge is reported, not hidden as fresh
        stale = [f"the freshness check does not run: {type(e).__name__}: {e}"]
    return {"robot_hash": robot_hash, "stale": stale}


def extra_facts(spec, rig: str | None = None) -> dict:
    """What this project adds to the facts every hub serves: its machine, calibration and assets."""
    return {"machine": describe(spec, rig), "calibration": calibration(spec), "assets": assets()}


def power_info(live) -> dict | None:
    """The drives as the machine reports them (emu/real: a RealLive's session); None for the simulated one or before it is built."""
    session = None if live is None else live.session
    if session is None or not hasattr(session, "status"):
        return None
    st = session.status()
    return {"state": st.state, "drives": [str(d) for d in st.drives]}


def _git() -> str | None:
    from source import provenance  # lazy: importing source installs its recorder

    return provenance.commit()  # the string runs carry: `git describe --always --dirty --abbrev=12`


def handler(
    spec, live: Callable[[], object], rig: str | None = None, app: web.Application | None = None, siblings: tuple[int, ...] = ()
) -> Callable[[web.Request], Awaitable[web.Response]]:
    """The GET /api/deploy handler (host/server.py registers it, inside the access guard as every route): `live()` is the hub's session, or None.
    It adds `footprint`: the hub's process tree's memory per pid and role, sampled for the request (host/tools/footprint.py). Given the `app`, a
    watch of that tree runs with it, judging every sample, together with the `siblings` hubs' (their ports; each one's own tree from its /api/deploy), against the
    limits and saying so in the log."""
    inner = hwc_deployinfo.handler(
        paths.ROOT,
        lambda: paths.state_dir(),
        schema=SCHEMA,
        service_env=SERVICE_ENV,
        git=_git,
        extra_facts=lambda: extra_facts(spec, rig),
        live_status=lambda: power_info(live()),
        claim_status=lambda: leasing.claim_info(live()),
    )

    if app is not None:
        origins = {r["name"]: r["origin"] for r in hubs.table() if r["port"] in siblings}
        watch = footprint.Watch(peers=footprint.peers_of(origins))

        async def start(_app: web.Application) -> None:
            watch.start()

        async def stop(_app: web.Application) -> None:
            await asyncio.get_running_loop().run_in_executor(None, watch.stop)

        app.on_startup.append(start)
        app.on_cleanup.append(stop)

    async def serve(request: web.Request) -> web.Response:
        resp = await inner(request)
        out = json.loads(resp.text or "{}")
        out["footprint"] = await asyncio.get_running_loop().run_in_executor(None, footprint.sample)  # (a few ms of libproc calls: off the loop)
        return web.json_response(out)

    return serve
