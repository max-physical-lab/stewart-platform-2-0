"""host/session/modegate.py: the readiness document and its one table of codes.

`report(live, revs)` is hello.readiness and the `{type: readiness}` message (host/served/readypush.py sends it when its content changes; the request's reply adds `to`).
`snapshot(live)` reads what the rules need off the live session (read-only, and it never raises: a session that is not up is refused everything); `missing(snap, mode)` is the rule table,
pure, one list per mode. A machine whose kind is unknown (missing, or not emu or real) is refused every mode (`kind`). The real
machine and its emulator run the rules: idle holds, and nothing refuses it; stream, move and script (the S0 modes) need what every
motion does; a mode with a ladder stage (host/safety/ladder.py stage_of) also needs its own things and the deploy's `stage_max` to reach
it, and no stage waits for another's trial (#623).
Every `missing[].code` is a key of CODES.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Protocol, TypedDict

from core import fileid, paths

if TYPE_CHECKING:
    from host.session.modectx import TiltPlant
from host.base.rigdata import PLATFORM
from host.cal.calstore import CalStore
from host.safety.ladder import FIRST_SCALE, Ladder, scale_ok, signature, stage_of
from host.machine.machine import zeros_refusal
from host.rules.zeros import DOUBT, INJECTED, REMEDIES, ZeroTrust, trust_of
from host.machine.timing import BUILT, FILES, FIRMWARE
from source.assetsfresh import delivery_check
from host.base.linkvocab import Status
from host.contract.modereg import MODES, RUNS, TILT_MODES
from hw.ball import BENCH

# code -> what it means (the `why` a missing entry carries unless it says more).
CODES = {
    "kind": "the machine's kind is unknown (not emu or real)",
    "delivery": "delivery.json is missing or stale: no motion can be planned",
    "zeros": "the zeros are doubted (host/rules/zeros.py REMEDIES: the why names the remedy)",
    "power": "the machine is not on",
    "pose": "the pose is unknown",
    "lease": "this page does not hold the lease",
    "busy": "a script is running",
    "step": "a calibration step is not done",
    "camera": "no camera, or a stale, dead or slow one",
    "ball": "not this mode's ball",
    "tilt_cap": "motion_space.json has no Balance cone for this ball (npm run space)",
    "planner": "the planner process is not alive or not warm",
    "stage_max": "past the stage this deploy opens",
    "lag": "the ball's lag fit failed",
    "unreadable": "a file or the session could not be read (the read error is the reason): the rule cannot be judged",
}
HINTS: dict[
    str, str
] = {}  # code -> a host.client command line that resolves it (test_every_hint_parses checks each one); zeros' is its kind's (REMEDIES)
STEP_NEEDS: dict[
    str, tuple[str, ...]
] = {}  # mode -> calibration steps it needs; balance (S2) runs at its bring-up tier without them
BALLS: dict[str, tuple[str, ...]] = {}  # mode -> the balls it takes (unlisted: any)


class _MissingCore(TypedDict):
    code: str  # a key of CODES
    why: str
    hint: str | None  # a host.client command line that resolves it (None: none yet)


class Missing(_MissingCore, total=False):
    """One refusal; `step` is the calibration step's name, for a step refusal only."""

    step: str


class Scale(TypedDict):
    """A stage's scale: the largest passed (done) and the allowance now (allowed)."""

    done: float
    allowed: float


class StageView(TypedDict):
    """One mode's readiness: ok, its stage and scale (None when it has none or is refused), the tilt cap, and what is missing."""

    ok: bool
    stage: str | None
    scale: Scale | None
    tiltCapDeg: float | None
    missing: list[Missing]


class ZeroFact(TypedDict):
    """Where the encoders' zero came from: the calibration store's rev it was written at, the writer (host/cal/calstore.py `host_writes`: host:rezero,
    host:trim, ...) and when (ISO time). The camera's re-zero and the IMU's turn check write through the same record."""

    rev: int
    actor: str
    at: str


class Readiness(TypedDict):
    """The readiness document (hello.readiness): every mode's view, under the machine's kind, and the zero's provenance (None: no host
    writer has written it: a seed or a bring-up file)."""

    rev: int
    kind: str | None
    rig: str
    modes: dict[str, StageView]
    zero: ZeroFact | None


class SensorLike(Protocol):
    """The camera the readiness reads (host/served/realsensor.py): its state word, and why it is dead (None: it is not)."""

    fault: str | None
    state: str


class RunnerLike(Protocol):
    """The tick's runner: the camera it reads, if any."""

    sensor: SensorLike | None


class HostLike(Protocol):
    """The host's facts the readiness reads: why the pose is unknown (None: it is not), its camera report when the camera saw the plate
    (host.lost_camera; None otherwise), and the mode it runs."""

    lost: str | None
    lost_camera: object
    mode: object


class ZerosHolderLike(Protocol):
    """The machine's zeros refusal: the flags Enable reads (host/rtclient/machine.py power), None when the zeros are trusted."""

    zeros_unverified: str | None
    zeros_injected: str | None

    @property
    def lost(self) -> str | None: ...
    def motor_supply(self) -> str | None: ...


class SessionLike(Protocol):
    """The live session the readiness reads (host/served/realsession.py): its machine status, machine's zeros, host, runner, ball."""

    machine: ZerosHolderLike
    host: HostLike
    runner: RunnerLike
    ball: str
    _twin: Sequence[TiltPlant] | None

    def status(self) -> Status: ...


@dataclass(frozen=True)
class Snapshot:
    kind: str | None = None  # emu | real; None: unknown, every mode is refused
    power: str = "off"
    motor: str | None = (
        None  # the motor supply's switch: on | off; None: no switch to tell (host/machine/motorsupply.py)
    )
    lost: str | None = None  # the pose's reason it is unknown (host.lost), or None
    busy: bool = False  # a script is running
    steps: dict[str, str] = field(default_factory=dict)  # step -> todo | done | failed | stale
    camera: str = "none"  # none | idle | opening | live | stale | dead | slow  (idle, opening: a camd camera a ball run opens, host/served/realsensor.py)
    camera_why: str | None = None  # why it is dead, None when it is not
    ball: str = BENCH
    stage_max: str | None = (
        None  # the furthest stage the deploy opens: --stage-max (SP2_STAGE_MAX), None when the hub was started without one
    )
    tilt_cap: float | None = None  # deg, the Balance cone of this ball (the twin's), None: not known
    tilt_why: str | None = None  # why the cap cannot be read (modectx.tilt_cap's reason), when it cannot
    planner: bool = False  # the twin (plan and lag fit) is built
    zero: ZeroFact | None = None  # where the encoders' zero came from (the readiness shows it: zero_fact)
    zeros: str | None = (
        None  # the machine's zeros refusal (host/rules/zeros.py), the same text Enable gives; None: trusted
    )
    zeros_kind: str | None = (
        None  # the kind of that refusal (zeros.DOUBT | zeros.INJECTED): its remedy is the zeros blocker's hint
    )
    turns_proven: bool = (
        False  # doubted, but the whole turns are proven: a move home is let through (zeros.PROVEN_ACTIONS)
    )
    sig: str = "none"  # the calibration signature the ladder's evidence must match (host/safety/ladder.py signature)
    ladder: Ladder | None = None
    delivery: str | None = (
        None  # why no motion can be planned on the delivery measurement (the planner's own refusal, delivery_fault), or None
    )
    unread: str | None = (
        None  # a read that failed (the calibration file, the session): every mode that needs it is refused with this error
    )


def _missing(code: str, why: str | None = None, step: str | None = None) -> Missing:
    assert code in CODES, code
    out: Missing = {"code": code, "why": why or CODES[code], "hint": HINTS.get(code)}
    if step is not None:
        out["step"] = step
    return out


def _zeros_blocker(snap: Snapshot) -> list[Missing]:
    """The zeros refusal as the mode's first blocker when the zeros are doubted (its hint: its kind's remedy command); none when trusted."""
    if snap.zeros is None:
        return []
    out = _missing("zeros", snap.zeros)
    out["hint"] = REMEDIES[snap.zeros_kind or DOUBT][1]
    return [out]


def _power_why(snap: Snapshot) -> str:
    """What leads to `on`: the supply's switch first when it is off (Enable is refused until then)."""
    return (
        "the motor supply is off: Motor on, then Enable"
        if snap.motor == "off"
        else f"the machine is {snap.power}: Enable it first"
    )


def zeros_kind_of(unverified: str | None, injected: str | None) -> str | None:
    """The kind of the zeros refusal the machine shows (a real doubt first, as zeros_refusal): DOUBT or INJECTED; None when trusted."""
    return DOUBT if unverified is not None else INJECTED if injected is not None else None


def _rank(stage: str | None) -> int:
    return 0 if stage is None else int(stage[1:])


def _motion_missing(snap: Snapshot, mode: str) -> list[Missing]:
    """What every motion is refused for, whatever its mode."""
    out: list[Missing] = [] if snap.delivery is None else [_missing("delivery", snap.delivery)]
    if not (mode == "move" and snap.turns_proven):
        # before power: the remedy starts from any power, and an Enable alone still leaves the motion refused
        out += _zeros_blocker(snap)
    if snap.power != "on":
        out.append(_missing("power", _power_why(snap)))
    if snap.lost:
        out.append(_missing("pose", snap.lost))
    if snap.busy:
        out.append(_missing("busy"))
    return out


def missing(snap: Snapshot, mode: str) -> list[Missing]:
    """The codes a motion of this mode is refused for on this machine, in the order a page shows them (none: it may start). `delivery` refuses
    every mode that moves: their plans are budgeted on it (host/rules/plan.py)."""
    if snap.kind not in ("emu", "real"):
        return [_missing("kind")]
    if mode == "idle":  # a hold: it moves nothing
        return []
    if (
        snap.unread is not None
    ):  # a read failed: nothing about this mode can be judged, and no default (power off) is blamed
        return [_missing("unreadable", snap.unread)]
    out = _motion_missing(snap, mode)
    if mode in RUNS:
        return out
    out += [
        _missing("step", f"calibration step {st} is {snap.steps.get(st, 'todo')}", step=st)
        for st in STEP_NEEDS.get(mode, ())
        if snap.steps.get(st) != "done"
    ]
    camera_on = snap.camera != "none"
    spec = MODES.get(mode)  # (an unknown mode needs nothing here: its refusal is the caller's)
    if (
        spec is not None and "camera" in spec.needs and camera_on and snap.camera not in ("live", "idle", "opening")
    ):  # only a mode that uses it (modereg needs)
        why = f"camera is {snap.camera}" + ("" if snap.camera_why is None else f": {snap.camera_why}")
        out.append(_missing("camera", why))  # Balance without one is S1; Stream never needs it
    if mode in BALLS and snap.ball not in BALLS[mode]:
        out.append(_missing("ball", f"the ball is {snap.ball}: {mode} takes {' or '.join(BALLS[mode])}"))
    if mode in TILT_MODES and snap.tilt_cap is None:
        out.append(_missing("tilt_cap", snap.tilt_why or None))
    if not snap.planner:
        out.append(_missing("planner"))
    stage = stage_of(mode, camera_on)
    if stage is None:
        return out
    if snap.stage_max is None:
        out.append(_missing("stage_max", "no stage is open on this deploy"))
    elif _rank(stage) > _rank(snap.stage_max):
        out.append(_missing("stage_max", f"{stage} is past the stage this deploy opens ({snap.stage_max})"))
    return out


def _stage_view(snap: Snapshot, mode: str, miss: list[Missing]) -> StageView:
    stage = stage_of(mode, snap.camera != "none")
    view: StageView = {"ok": not miss, "stage": stage, "scale": None, "tiltCapDeg": None, "missing": miss}
    if stage is not None and not miss:
        view["scale"] = {
            "done": snap.ladder.done(stage, snap.sig) if snap.ladder else 0.0,
            "allowed": snap.ladder.allowed(stage, snap.sig) if snap.ladder else FIRST_SCALE,
        }
        view["tiltCapDeg"] = snap.tilt_cap
    return view


class SpecLike(Protocol):
    kind: str


class LiveLike(Protocol):
    """The served session the readiness reads (host/served/reallive.py RealLive): its spec, its stage cap, its session (None: none up)."""

    spec: SpecLike
    stage_max: str | None
    session: SessionLike | None


def snapshot(live: LiveLike) -> Snapshot:
    """What the rules read off `live` (its spec's kind, its session). Never raises: anything not readable makes its rule refuse.
    A live with no spec (None) is an unknown kind, refused; a session that is not up is None, and every rule refuses."""
    spec = live.spec  # None: an unknown kind, refused (not raised)
    kind: str | None = None if spec is None else spec.kind
    kind = kind if kind in ("emu", "real") else None
    if kind is None:
        return Snapshot(kind=None)
    stage_max: str | None = live.stage_max
    snap = Snapshot(
        kind=kind,
        ladder=Ladder(paths.state_dir() / ("ladder.json" if kind == "real" else "ladder.emu.json"), kind),
        stage_max=stage_max,
        delivery=delivery_fault(),
    )
    s: SessionLike | None = live.session
    if s is None:
        return snap
    try:
        return _session_snapshot(snap, s, kind)
    except Exception as e:  # noqa: BLE001 a read that fails is the machine's refusal, with its error: never a default power (off) blamed
        return replace(snap, unread=f"{type(e).__name__}: {e}")


def _session_snapshot(snap: Snapshot, s: SessionLike, kind: str) -> Snapshot:
    """The session's facts and the calibration's (read by _calibration); raises on a read that fails (snapshot says why)."""
    doc, steps = _calibration(kind)
    twin: Sequence[TiltPlant] | None = s._twin  # the built twin; None before the first Balance, not a lazy build
    cap, why = _cap(twin)
    sensor = s.runner.sensor
    return replace(
        snap,
        power=s.status().state,
        motor=None
        if s.machine.lost is not None
        else s.machine.motor_supply(),  # (a link that is down: the last word is stale)
        lost=_pose_lost(s.host),
        busy=_busy(s),
        steps=steps,
        camera="none" if sensor is None else sensor.state,
        camera_why=None if sensor is None else sensor.fault,
        ball=s.ball,
        planner=twin is not None,
        tilt_cap=cap,
        tilt_why=why,
        zero=zero_fact(doc),
        zeros=zeros_refusal(
            s.machine.zeros_unverified, s.machine.zeros_injected
        ),  # (what Enable reads: one source for the refusal and this report)
        zeros_kind=zeros_kind_of(s.machine.zeros_unverified, s.machine.zeros_injected),
        turns_proven=trust_of(s.machine) is ZeroTrust.WHOLE_TURNS,
        sig=signature(doc.get("legmap"), doc.get("sign"), doc.get("turns"), doc.get("zero"), doc.get("current_ma")),
    )


def zero_fact(doc: dict) -> ZeroFact | None:
    """The zero's provenance from the store's `host_writes` (host/cal/calstore.py), or None when no host writer has written it."""
    w = (doc.get("host_writes") or {}).get("zero")
    if not isinstance(w, dict) or not isinstance(w.get("rev"), int):
        return None
    return {"rev": w["rev"], "actor": str(w.get("actor")), "at": str(w.get("at"))}


_delivery_memo: tuple[object, str | None] | None = None  # (the path and the judged files' identities, the refusal)


def delivery_fault() -> str | None:
    """Why the planner refuses the delivery measurement (source/assetsfresh.py delivery_check, in its words), or None. Judged again only when a file
    the judge reads changed (the readiness reads it every frame): a checkout pulled under a running hub goes stale here."""
    global _delivery_memo
    path = paths.delivery_json()
    key = (path, *(fileid.identity(p) for p in (path, *(path.parent / n for n in BUILT), FILES[-1], *FIRMWARE)))
    memo = _delivery_memo
    if memo is not None and memo[0] == key:
        return memo[1]
    try:
        delivery_check(path)
        why = None
    except RuntimeError as e:
        why = str(e)
    except Exception as e:  # noqa: BLE001 a file the judge cannot read is the refusal, with its error
        why = f"{type(e).__name__}: {e}"
    _delivery_memo = (key, why)
    return why


_cal_memo: dict[
    Path, tuple[object, tuple[dict, dict[str, str]]]
] = {}  # the calibration's read, by its file's identity and the kind it was read as
_cal_lock = threading.Lock()


def _calibration(kind: str) -> tuple[dict, dict[str, str]]:
    """The calibration file (its object) and the bring-up steps' status in it, read again only when the file changed (core/fileid.py: the
    readiness reads it every frame). Raises when it cannot be read."""
    from host.cal.calfile import STEPS, CalFile  # the bring-up file's own status (stale: DEPENDS, PRODUCES)

    path = paths.calibration_path()
    key = (fileid.identity(path), kind)
    with _cal_lock:
        hit = _cal_memo.get(path)
    if hit is not None and hit[0] == key:
        return hit[1]
    doc = CalStore(path).read()
    cf = CalFile(path, kind=doc.get("kind", kind))
    val = (doc, {st: cf.status(st) for st in STEPS})
    with _cal_lock:
        _cal_memo[path] = (key, val)
    return val


POSE_CAMERA = (
    "the crank angles have no platform pose; the camera sees the plate (the host's lost report has its pose and age)"
)


def _pose_lost(host: HostLike) -> str | None:
    """The pose's reason for the document: the same words every frame while the pose stays lost. host.lost carries the camera's pose and
    its age (they change every frame: the frame carries them), so a camera-seen loss says the words here; a document whose words do not
    change is not pushed again (realframe/readypush)."""
    if host.lost is None:
        return None
    return POSE_CAMERA if host.lost_camera is not None else host.lost


def _cap(twin: Sequence[TiltPlant] | None) -> tuple[float | None, str | None]:
    """The Balance tilt cap the readiness gate reads (host/session/modectx.py tilt_cap: the reason when it cannot be read; None: no twin yet)."""
    from host.session.modectx import tilt_cap

    if twin is None:
        return None, None
    cap, why = tilt_cap(twin[0])
    return (None if why is not None else cap), why


def _busy(s: SessionLike) -> bool:
    from host.session.scriptrun import ScriptRun

    return isinstance(s.host.mode, ScriptRun)


class Revisions:
    """One live's readiness revisions. The revision moves when the document's content does (a repeat keeps it), so the page's `newer`
    and the push's change test agree. Each live owns one (host/served/readypush.py): the hello and the frame thread stamp through its lock."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rev = 0
        self._key: str | None = None

    def stamp(self, body: Mapping[str, object]) -> int:
        key = json.dumps(body, sort_keys=True)
        with self._lock:
            if key != self._key:
                self._rev += 1
                self._key = key
            return self._rev


def _mode_view(snap: Snapshot, mode: str) -> StageView:
    """One mode's view. A rule that cannot be read (a file it reads is corrupt) refuses that mode with the read error as its reason: the
    document is still whole, and the other modes are unaffected."""
    try:
        return _stage_view(snap, mode, missing(snap, mode))
    except Exception as e:  # noqa: BLE001 the read error is the mode's refusal, its words (code unreadable), not a dead document
        return {
            "ok": False,
            "stage": stage_of(mode, snap.camera != "none"),
            "scale": None,
            "tiltCapDeg": None,
            "missing": [_missing("unreadable", f"{type(e).__name__}: {e}")],
        }


def report(live: LiveLike, revs: Revisions) -> Readiness:
    """The readiness document of `live`'s machine: every mode's ok, stage, scale, tilt cap and missing list, and the zero's provenance. Its rev is
    `revs`'s: it moves only when the content does."""
    snap = snapshot(live)
    modes = {m: _mode_view(snap, m) for m in MODES}
    content = {"kind": snap.kind, "rig": PLATFORM, "modes": modes, "zero": snap.zero}
    return {"rev": revs.stamp(content), "kind": snap.kind, "rig": PLATFORM, "modes": modes, "zero": snap.zero}


def require(snap: Snapshot, mode: str, msg: Mapping[str, object]) -> tuple[str | None, float | None]:
    """(stage, scale) a start of `mode` runs at on this machine. ValueError naming EVERY missing item, one line each (nothing
    changed); a mode with no stage (idle, stream, move, script) runs at (None, None). `msg.scale` (default: the allowance) is checked
    against the ladder's allowance (ValueError: the allowance, so the page can say it)."""
    view = _stage_view(snap, mode, missing(snap, mode))
    if not view["ok"]:
        raise ValueError(
            f"mode {mode}: not ready:\n" + "\n".join(f"  {x['code']}: {x['why']}" for x in view["missing"])
        )
    if view["stage"] is None:
        return None, None
    granted = view["scale"]
    assert granted is not None  # a stage that is not refused has its scale (_stage_view)
    scale = scale_ok(
        msg.get("scale", granted["allowed"]), granted["allowed"], f"mode {mode}", f" for {view['stage']} now"
    )
    return view["stage"], scale
