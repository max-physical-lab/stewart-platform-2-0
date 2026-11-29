"""host/modegate.py: the readiness document (08 §4.3) and its one table of codes.

`report(live)` is hello.readiness and the `{type: readiness}` message. `snapshot(live)` reads what the rules need off the live
session (read-only, and it never raises: a session that is not up is refused everything); `missing(snap, mode)` is the rule table,
pure, one list per mode. The simulation runs every mode (no rules); the real machine and its emulator run the rules: idle, move
and script (the S0 modes) at once, the rest through the ladder (host/ladder.py: a stage opens after the one before has passed on
this machine, under this calibration's signature, and within `--stage-max`). Every `missing[].code` is a key of CODES.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any

from . import calsign, paths
from .calstore import CalStore
from .ladder import FIRST_SCALE, Ladder, signature, stage_of
from .modereg import MODES

# 08 §4.3: code -> what it means (the `why` a missing entry carries unless it says more). No `ext` (00-R27).
CODES = {
    "rig": "the legs' rig is not the platform's (or its crank lengths do not match the CAD or the calibration's stamp)",
    "signoff": "the calibration is not signed off",
    "power": "the machine is not on",
    "pose": "the pose is unknown",
    "lease": "this page does not hold the lease",
    "busy": "a move or a script is running",
    "step": "a calibration step is not done",
    "camera": "no camera, or a stale, dead or slow one",
    "ball": "not this mode's ball",
    "tilt_cap": "motion_space.json has no Balance cone for this ball (npm run space)",
    "ladder": "the stage before has not passed",
    "planner": "the planner process is not alive or not warm",
    "stage_max": "past this deploy's --stage-max",
    "lag": "the ball's lag fit failed",
}
HINTS: dict[str, str] = {}  # code -> a host.client command line that resolves it (12 §6 test_every_hint_parses); none yet
RUNS = ("idle", "move", "script")  # the S0 modes: what the real host runs today (docs/bringup.md §3)
STEP_NEEDS = {"catch": ("level-final", "latency", "camera"), "return": ("level-final", "latency", "camera", "ball"),
              "rally": ("level-final", "latency", "camera", "rally")}  # 08 §5; balance (S2) runs at its bring-up tier without them
BALLS = {"catch": ("golf", "pingpong"), "rally": ("tennis",)}  # 08 §4.2: the balls a mode takes (any other: not listed)
TILT_MODES = ("balance", "catch", "return", "rally")  # the modes with a tilt cap (the twin's Balance cone)
_rev = [0]


@dataclass(frozen=True)
class Snapshot:
    kind: str = "sim"  # sim | emu | real
    rig: str = "platform"
    power: str = "off"
    lost: str | None = None  # the pose's reason it is unknown (host.lost), or None
    busy: bool = False  # a script is running
    signed: bool = False  # calsign.verdict is ok
    steps: dict[str, str] = field(default_factory=dict)  # step -> todo | done | failed | stale
    camera: str = "none"  # none | live | stale | dead | slow
    ball: str = "golf"
    stage_max: str | None = None  # --stage-max, when the deploy sets it
    tilt_cap: float | None = None  # deg, the Balance cone of this ball (the twin's), None: not known
    tilt_why: str | None = None  # why the cap cannot be read (modectx.tilt_cap's reason), when it cannot
    planner: bool = False  # the twin (plan and lag fit) is built
    sig: str = "none"  # the calibration signature the ladder's evidence must match (host/ladder.py signature)
    ladder: Ladder | None = None


def _missing(code: str, why: str | None = None, **extra: Any) -> dict:
    assert code in CODES, code
    return {"code": code, "why": why or CODES[code], "hint": HINTS.get(code), **extra}


def _rank(stage: str | None) -> int:
    return 0 if stage is None else int(stage[1:])


def missing(snap: Snapshot, mode: str) -> list[dict]:
    """The codes this mode is refused for on this machine, in the order a page shows them (none: it may run)."""
    if snap.kind == "sim":
        return []
    if snap.rig != "platform":
        return [] if mode == "idle" else [_missing("rig", f"rig {snap.rig}: no platform")]
    if mode in RUNS:
        return []
    out: list[dict] = []
    if not snap.signed:
        out.append(_missing("signoff"))
    if snap.power != "on":
        out.append(_missing("power", f"the machine is {snap.power}: Enable it first"))
    if snap.lost:
        out.append(_missing("pose", snap.lost))
    if snap.busy:
        out.append(_missing("busy"))
    out += [_missing("step", f"calibration step {st} is {snap.steps.get(st, 'todo')}", step=st)
            for st in STEP_NEEDS.get(mode, ()) if snap.steps.get(st) != "done"]
    camera_on = snap.camera != "none"
    if (mode != "balance" or camera_on) and snap.camera != "live":
        out.append(_missing("camera", f"camera is {snap.camera}"))
    if mode in BALLS and snap.ball not in BALLS[mode]:
        out.append(_missing("ball", f"the ball is {snap.ball}: {mode} takes {' or '.join(BALLS[mode])}"))
    if mode in TILT_MODES and snap.tilt_cap is None:
        out.append(_missing("tilt_cap", snap.tilt_why or None))
    if mode != "idle" and not snap.planner:
        out.append(_missing("planner"))
    stage = stage_of(mode, camera_on)
    if stage is None:
        return out
    if snap.stage_max is None:
        out.append(_missing("stage_max", "pass --stage-max to open this deploy's stages"))
    elif _rank(stage) > _rank(snap.stage_max):
        out.append(_missing("stage_max", f"{stage} is past this deploy's --stage-max {snap.stage_max}"))
    prev = f"S{_rank(stage) - 1}"
    if _rank(stage) > 1 and not (snap.ladder is not None and snap.ladder.passed(prev, snap.sig)):
        best = snap.ladder.done(prev, snap.sig) if snap.ladder is not None else 0.0
        out.append(_missing("ladder", f"{prev} has not passed on this machine (best so far {best:g})"))
    return out


def _stage_view(snap: Snapshot, mode: str, miss: list[dict]) -> dict:
    stage = stage_of(mode, snap.camera != "none")
    view: dict[str, Any] = {"ok": not miss, "stage": stage, "tier": None, "scale": None, "tiltCapDeg": None, "missing": miss}
    if stage is not None and not miss:
        view["tier"] = "calibrated" if snap.steps.get("level-final") == "done" else "bring-up"
        view["scale"] = {"done": snap.ladder.done(stage, snap.sig) if snap.ladder else 0.0,
                         "allowed": snap.ladder.allowed(stage, snap.sig) if snap.ladder else FIRST_SCALE}
        view["tiltCapDeg"] = snap.tilt_cap
    return view


def snapshot(live) -> Snapshot:
    """What the rules read off `live` (its spec's kind, its rig, its session). Never raises: anything not readable makes its rule refuse."""
    spec = getattr(live, "spec", None)
    kind = getattr(spec, "kind", None) or "sim"
    kind = kind if kind in ("emu", "real") else "sim"
    rig = str(getattr(live, "rig_kind", None) or "platform")
    if kind == "sim":
        return Snapshot(kind="sim", rig=rig)
    snap = Snapshot(kind=kind, rig=rig, ladder=Ladder(paths.state_dir() / ("ladder.json" if kind == "real" else "ladder.emu.json"), kind),
                    stage_max=getattr(live, "stage_max", None))
    s = getattr(live, "session", None)
    if s is None:
        return snap
    with contextlib.suppress(Exception):
        doc = CalStore(paths.calibration_path()).read()
        steps = {}
        with contextlib.suppress(Exception):
            from ident.calfile import STEPS, CalFile  # noqa: PLC0415 — the bring-up file's own status (stale: DEPENDS, PRODUCES)

            cf = CalFile(paths.calibration_path(), kind=doc.get("kind", kind))
            steps = {st: cf.status(st) for st in STEPS}
        twin = getattr(s, "_twin", None)
        cap, why = _cap(twin)
        sensor = s.runner.sensor
        snap = Snapshot(kind=kind, rig=rig, power=s.status().state, lost=s.host.lost, busy=_busy(s),
                        signed=calsign.verdict(doc).ok, steps=steps,
                        camera="none" if sensor is None else ("dead" if sensor.fault else sensor.state),
                        ball=s.ball, stage_max=snap.stage_max, planner=twin is not None,
                        tilt_cap=cap, tilt_why=why,
                        sig=signature(doc.get("legmap"), doc.get("sign"), doc.get("turns"), doc.get("zero"), doc.get("current_ma")),
                        ladder=snap.ladder)
    return snap


def _cap(twin) -> tuple[float | None, str | None]:
    """The Balance tilt cap the readiness gate reads (host/modectx.py tilt_cap: the reason when it cannot be read; None: no twin yet)."""
    from .modectx import tilt_cap  # noqa: PLC0415
    from balance.control import ControlSpec  # noqa: PLC0415 — (the spec's tilt limit is the cap's other half)

    if twin is None:
        return None, None
    cap, why = tilt_cap(twin[0], ControlSpec())
    return (None if why is not None else cap), why


def _busy(s) -> bool:
    from .scriptrun import ScriptRun  # noqa: PLC0415

    return isinstance(s.host.mode, ScriptRun)


def report(live) -> dict:
    """The readiness document of `live`'s machine (08 §4.3): every mode's ok, stage, tier, scale, tilt cap and missing list."""
    snap = snapshot(live)
    _rev[0] += 1
    return {"rev": _rev[0], "kind": snap.kind, "rig": snap.rig,
            "modes": {m: _stage_view(snap, m, missing(snap, m)) for m in MODES}}


def require(snap: Snapshot, mode: str, msg: dict) -> tuple[str | None, str | None, float | None]:
    """(stage, tier, scale) a start of `mode` runs at on this machine. ValueError naming EVERY missing item, one line each (nothing
    changed); a mode with no stage (idle, move, script) runs at (None, None, None). `msg.scale` (default FIRST_SCALE) is checked
    against the ladder's allowance (ValueError: the allowance, so the page can say it)."""
    view = _stage_view(snap, mode, missing(snap, mode))
    if not view["ok"]:
        raise ValueError(f"mode {mode}: not ready:\n" + "\n".join(f"  {x['code']}: {x['why']}" for x in view["missing"]))
    if view["stage"] is None:
        return None, None, None
    scale = msg.get("scale", FIRST_SCALE)
    allowed = view["scale"]["allowed"]
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or not 0 < scale <= allowed + 1e-12:
        raise ValueError(f"mode {mode}: scale {scale!r}: the ladder allows at most {allowed:.3g} for {view['stage']} now")
    return view["stage"], view["tier"], float(scale)


def refusal(doc: dict, mode: str) -> str | None:
    """Why `mode` may not run now (its missing codes and words), or None."""
    m = doc["modes"].get(mode)
    if m is None or m["ok"]:
        return None
    return f"mode {mode}: not ready: " + "; ".join(f"{x['code']}: {x['why']}" for x in m["missing"])

