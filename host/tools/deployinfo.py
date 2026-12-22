"""GET /api/deploy (sp2.deploy/1): what this server is — which service, which commit, which machine, its calibration and assets, where its state
lives, and (emu/real) the drives' power. The machinery (the facts read once off the loop, `sha` and `dirty` parsed from the describe string,
`power` with the one `energized` predicate) is hw-console's, hwc/serve/deployinfo.py; this module keeps what is Stewart's: the machine, the real
machine's calibration file, the assets' freshness, and the power as a RealLive's session reports it.

deploy/deploy-felix.sh polls `sha` to know the new one answers; host/tools/deploygate.py reads `energized` before a real deploy; the pill shows
the two hubs' `sha` side by side. Imports no simulator (tests/test_real_no_sim_imports.py): the heavy readers load inside `extra_facts`."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable

from aiohttp import web
from hwc.serve import deployinfo as hwc_deployinfo

from core import paths
from core.rig import rig_of
from host import jsonlog
from host.base.stallwatch import LoopWatch
from host.base.buildid import BUILD
from host.base.rigdata import PLATFORM
from host.rtclient import env as rtenv
from host.cal import zerogate
from host.rules import robotjson
from host.session import holding, leasing
from host.tools import footprint, hubs

__all__ = [
    "DRIVING",
    "SCHEMA",
    "SERVICE_ENV",
    "assets",
    "calibration",
    "describe",
    "energized",
    "extra_facts",
    "git_text",
    "handler",
    "hold_off",
    "power_info",
]

SCHEMA = "sp2.deploy/1"
SERVICE_ENV = "SP2_SERVICE"  # deploy/sp2-host.sh sets it (sim | real | camd); a hand-started server is `dev`
DRIVING = hwc_deployinfo.DRIVING
energized = (
    hwc_deployinfo.energized
)  # the one power predicate (hwc/serve/deployinfo.py): served, and read by the deploy gate and jobdesk's bench probe
SLOW_S = 0.5  # s: an answer this slow is logged with what took it (#807: the watchdog gives up after 1 s)
_LOG = logging.getLogger(__name__)


def describe(spec, rig: str | None = None) -> dict:
    """The machine as the pill and /api/deploy name it: kind, device (real only), rig."""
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
    from source import (
        assetsfresh,
    )  # the one freshness judgement (the deploy's and the harvest's)  # lazy: keeps host.server startup unchanged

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
    """What this project adds to the facts every hub serves: its machine, the runner it uses and its daemon's key (#1285), calibration and assets."""
    runner, daemon = rtenv.runner(spec.kind)
    return {
        "machine": describe(spec, rig),
        "runner": runner,
        "daemon": daemon,
        "calibration": calibration(spec),
        "assets": assets(),
    }


def _machine_session(live):
    """An emulated or real machine's session (a RealLive's); None for the simulated one or before it is built."""
    session = None if live is None else live.session
    return session if hasattr(session, "status") else None


def power_info(live) -> dict | None:
    """The drives as the machine reports them; None for the simulated one or before it is built."""
    if (session := _machine_session(live)) is None:
        return None
    st = session.status()
    return {"state": st.state, "drives": [str(d) for d in st.drives]}


def loop_info(live) -> dict | None:
    """How the control loop keeps its deadline: `target_gap_ms` is the daemon's RT tick lateness max over its recent ring, in ms (the
    host-load signal; not a gap between TARGET writes, the key name is kept for jobdesk; None until the daemon has measured it), and the tick's counters since the session began (ticks, overruns, skipped, None until a daemon sends such a count: it sends none, so the trial's `overrun` share rests on overruns). A reader that
    keeps two answers has the share between them: jobdesk's bench log, every 5 s of a REAL window. None where there is no link (the simulated
    machine, or before it is built)."""
    session = _machine_session(live)
    if session is None or (link := session.machine.link) is None:
        return None
    ticks, overruns, skipped, _ = session.runner.mark()
    return {"target_gap_ms": link.target_gap_ms(), "ticks": ticks, "overruns": overruns, "skipped": skipped}


def hold_off(live) -> dict | None:
    """SC9's stall window as the bench's queue reads it (host/cal/zerogate.py hold_off): how long a driving verb is still refused for a host
    stall, and why; None where there is no machine session (the simulated one, or before it is built) or no such window."""
    return None if _machine_session(live) is None else zerogate.hold_off(live)


def git_text() -> str | None:
    from source import provenance  # lazy: importing source installs its recorder

    return provenance.commit()  # the string runs carry: `git describe --always --dirty --abbrev=12`


class _Facts:
    """What does not change while the hub runs (`git describe`, the machine, calibration and assets), read once under a lock: the hub starts
    reading them as soon as it is up, so the first request finds them done (it took 1.0-1.4 s after each restart, and two first requests
    read them twice: #807, `deploy_slow` in real.err.log), and a request that comes first waits for that one read."""

    def __init__(self, spec, rig: str | None):
        self._spec, self._rig, self._lock = spec, rig, threading.Lock()
        self._read: tuple[str | None, dict] | None = None

    def get(self) -> tuple[str | None, dict]:
        with self._lock:
            if self._read is None:
                self._read = (git_text(), extra_facts(self._spec, self._rig))
            return self._read


def _loop_stalled(**fields) -> None:
    jsonlog.event(
        _LOG,
        logging.WARNING,
        "loop_stall",
        f"the event loop was held {fields['ms']:.0f} ms (no request answered meanwhile)",
        **fields,
    )


def handler(
    spec,
    live: Callable[[], object],
    rig: str | None,
    app: web.Application,
    siblings: tuple[int, ...] = (),
    warm: bool = False,
) -> Callable[[web.Request], Awaitable[web.Response]]:
    """The GET /api/deploy handler (host/server.py registers it, inside the access guard as every route): `live()` is the hub's session, or None.
    It adds `footprint`: the hub's process tree's memory per pid and role (host/tools/footprint.py), the newest sample of the watch that runs
    with `app` and judges every one, together with the `siblings` hubs' (their ports; each one's own tree from its /api/deploy), against the
    limits, saying so in the log. A request never scans the process table itself: that was 93-97 % of its time and grew with the machine's load
    (#807). The event loop is watched too (`loop_stall`), and a slow answer logged (`deploy_slow`). `warm`: the server's own run reads the fixed
    facts as soon as it is up (`_Facts`); a test's app leaves them to its first request."""
    facts = _Facts(spec, rig)
    inner = hwc_deployinfo.handler(
        paths.ROOT,
        lambda: paths.state_dir(),
        schema=SCHEMA,
        service_env=SERVICE_ENV,
        git=lambda: facts.get()[0],
        extra_facts=lambda: facts.get()[
            1
        ],  # (fixed: hwc builds them once, so what changes while the hub runs is added per request below)
        live_status=lambda: power_info(live()),
        claim_status=lambda: leasing.claim_info(live()),
    )

    origins = {r["name"]: r["origin"] for r in hubs.table() if r["port"] in siblings}
    watch = footprint.Watch(peers=footprint.peers_of(origins))
    beats: list[asyncio.Task] = []

    async def read_facts() -> None:
        try:
            await asyncio.get_running_loop().run_in_executor(None, facts.get)
        except Exception as e:  # noqa: BLE001 the first request reads them again and answers with the error; this is only the early start
            _LOG.warning("the facts of /api/deploy were not read at startup: %s: %s", type(e).__name__, e)

    async def start(_app: web.Application) -> None:
        watch.start()
        if warm:
            beats.append(asyncio.get_running_loop().create_task(read_facts()))
        beats.append(asyncio.get_running_loop().create_task(LoopWatch(_loop_stalled).run()))

    async def stop(_app: web.Application) -> None:
        for task in beats:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await asyncio.get_running_loop().run_in_executor(None, watch.stop)

    app.on_startup.append(start)
    app.on_cleanup.append(stop)

    async def serve(request: web.Request) -> web.Response:
        t0 = time.perf_counter()
        resp = await inner(request)
        t1 = time.perf_counter()
        out = json.loads(resp.text or "{}")
        out["build"] = BUILD  # what the pages this process serves are stamped with (web/shared/fresh.js)
        out["hold"] = (
            holding.shown()
        )  # the bench's hold changes while the hub runs: read now, never from hwc's once-built facts (#1088)
        out["footprint"] = watch.last or await asyncio.get_running_loop().run_in_executor(None, watch.latest)
        if loop := loop_info(live()):
            out["loop"] = loop
        if off := hold_off(live()):
            out["hold_off"] = off  # (jobdesk keeps the bench's holder from starting meanwhile, jobdesk#104)
        if (t2 := time.perf_counter()) - t0 >= SLOW_S:
            jsonlog.event(
                _LOG,
                logging.WARNING,
                "deploy_slow",
                f"/api/deploy took {(t2 - t0) * 1e3:.0f} ms (facts and power {(t1 - t0) * 1e3:.0f}, footprint {(t2 - t1) * 1e3:.0f})",
                status_ms=round((t1 - t0) * 1e3, 1),
                footprint_ms=round((t2 - t1) * 1e3, 1),
            )
        return web.json_response(out)

    return serve
