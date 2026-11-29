"""GET /api/deploy (sp2.deploy/1): what this server is — which service, which commit, which machine, its calibration and assets,
where its state lives, and (emu/real) the drives' power. deploy/deploy-felix.sh polls `sha` to know the new one answers;
host/deploygate.py reads `power` before a real deploy; the pill shows the two hubs' `sha` side by side.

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
from collections.abc import Callable

from aiohttp import web

from . import paths

SCHEMA = "sp2.deploy/1"
DESCRIBE = re.compile(r"(?:g)?([0-9a-f]{12})(-dirty)?$")
SERVICE_ENV = "SP2_SERVICE"  # deploy/sp2-host.sh sets it (sim | real | camd); a hand-started server is `dev`


def parse_describe(text: str | None) -> tuple[str | None, bool]:
    """`git describe --always --dirty --abbrev=12` -> (the commit's 12 hex digits, dirty); (None, False) without one."""
    m = DESCRIBE.search(text or "")
    return (m.group(1), m.group(2) is not None) if m else (None, False)


def describe(spec, rig: str | None = None) -> dict:
    """The machine as the pill and /api/deploy name it: kind, device (real only), rig (`platform` until P1.7's crank-level)."""
    return {"kind": spec.kind, "device": spec.device, "rig": rig or "platform"}


def calibration(spec) -> dict | None:
    """The real machine's calibration file as it is on disk (path, sha256, signed_off); None for sim and emu (emu is wired as the plant)."""
    if spec.kind != "real":
        return None
    p = paths.calibration_path()
    try:
        raw = p.read_bytes()
    except OSError:
        return {"path": str(p), "sha256": None, "signed_off": False}
    try:
        meta = json.loads(raw).get("meta") or {}
    except (ValueError, AttributeError):
        meta = {}
    return {"path": str(p), "sha256": hashlib.sha256(raw).hexdigest(), "rev": meta.get("rev"), "legacy": meta.get("legacy"),
            "signed_off": bool(meta.get("signed_off"))}


def stale_assets(lines: list[str]) -> list[str]:
    """source.provenance.report()'s lines that say a product is stale (the others say `fresh`)."""
    return [ln for ln in lines if " stale: " in ln]


def assets() -> dict:
    from source import provenance  # noqa: PLC0415 — reads the terms' modules

    from . import robotjson  # noqa: PLC0415
    try:
        robot_hash = robotjson.robot_hash(json.loads(paths.rig_json().read_text()))
    except (OSError, ValueError):
        robot_hash = None
    return {"robot_hash": robot_hash, "stale": stale_assets(provenance.report())}


def facts(spec, rig: str | None = None, started: float | None = None) -> dict:
    """Everything that does not change while the server runs."""
    from source import provenance  # noqa: PLC0415

    git = provenance.commit()
    sha, dirty = parse_describe(git)
    return {"schema": SCHEMA, "service": os.environ.get(SERVICE_ENV, "dev"), "pid": os.getpid(),
            "started": time.time() if started is None else started, "git": git, "sha": sha, "dirty": dirty, "cwd": str(paths.ROOT),
            "machine": describe(spec, rig), "calibration": calibration(spec), "assets": assets(), "state_dir": str(paths.state_dir())}


def power_info(live) -> dict | None:
    """The drives as the machine reports them (emu/real: a RealLive's session); None for the simulated one or before it is built."""
    session = getattr(live, "session", None)
    if session is None or not hasattr(session, "status"):
        return None
    st = session.status()
    return {"state": st.state, "drives": [str(d) for d in st.drives]}


def add_routes(app: web.Application, spec, live: Callable[[], object], rig: str | None = None) -> None:
    """GET /api/deploy on `app` (inside its access guard, as every route): `live()` is the hub's session, or None."""
    started = time.time()
    cached: list[dict] = []

    async def handler(_request: web.Request) -> web.Response:
        if not cached:  # git and the provenance read block: off the loop that sends the frames
            cached.append(await asyncio.get_running_loop().run_in_executor(None, facts, spec, rig, started))
        out = {**cached[0], "uptime_s": round(time.time() - started, 1)}
        if (p := power_info(live())) is not None:
            out["power"] = p
        return web.json_response(out)

    app.router.add_get("/api/deploy", handler)
