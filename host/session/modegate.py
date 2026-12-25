"""host/session/modegate.py: the readiness document and its one table of codes.

`report(live, revs)` is hello.readiness and the `{type: readiness}` message (host/served/readypush.py sends it when its content changes; the request's reply adds `to`).
`snapshot(live)` reads what the rules need off the live session (read-only, and it never raises: a session that is not up is refused everything); `missing(snap, mode)` is the rule table,
pure, one list per mode. A machine whose kind is unknown (missing, or not emu or real) is refused every mode (`kind`). The real
machine and its emulator run the rules: idle holds, and nothing refuses it; stream, move and script (modereg RUNS) need what every
motion does; Balance also needs its own things.
Every `missing[].code` is a key of CODES.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol, TypedDict

from core import fileid, paths

if TYPE_CHECKING:
    from host.session.modectx import TiltPlant
from host.base.rigdata import PLATFORM
from host.cal import imucal
from host.cal.calstore import CalStore
from host.rules.zeros import DOUBT, REMEDIES, ZeroTrust, trust_of
from host.machine.timing import BUILT, FILES, FIRMWARE
from source.assetsfresh import delivery_check
from host.base.linkvocab import Status
from host.contract.modereg import MODES, RUNS, TILT_MODES

# code -> what it means (the `why` a missing entry carries unless it says more).
CODES = {
    "kind": "the machine's kind is unknown (not emu or real)",
    "delivery": "delivery.json is missing or stale: no motion can be planned",
    "zeros": "the zeros are doubted (host/rules/zeros.py REMEDIES: the why names the remedy)",
    "power": "the machine is not on",
    "pose": "the pose is unknown",
    "busy": "a script is running",
    "camera": "no camera, or a stale, dead or slow one",
    "tilt_cap": "motion_space.json has no Balance cone for this ball (npm run space)",
    "imu_level": "the stored IMU level was measured through zeros the store has since replaced: a new zero makes it stale",
    "planner": "the planner process is not alive or not warm",
    "unreadable": "a file or the session could not be read (the read error is the reason): the rule cannot be judged",
}


class Missing(TypedDict):
    code: str  # a key of CODES
    why: str
    hint: str | None  # a host.client command line that resolves it (None: none yet)


class ModeView(TypedDict):
    """One mode's readiness: ok, the tilt cap (None when it has none or is refused), and what is missing."""

    ok: bool
    tiltCapDeg: float | None
    missing: list[Missing]


class ZeroFact(TypedDict):
    """Where the encoders' zero came from: the calibration store's rev it was written at, the writer (host/cal/calstore.py `host_writes`:
    host:rezero, ...) and when (ISO time). The camera's re-zero and the IMU's turn check write through the same record."""

    rev: int
    actor: str
    at: str


class Readiness(TypedDict):
    """The readiness document (hello.readiness): every mode's view, under the machine's kind, and the zero's provenance (None: no host
    writer has written it: a seed or a file made by hand)."""

    rev: int
    kind: str | None
    rig: str
    modes: dict[str, ModeView]
    zero: ZeroFact | None


class SensorLike(Protocol):
    """The camera the readiness reads (host/served/realsensor.py): its state word, and why it is dead (None: it is not)."""

    fault: str | None
    state: str


class RunnerLike(Protocol):
    """The tick's runner: the camera it reads, if any."""

    sensor: SensorLike | None


class HostLike(Protocol):
    """The host's facts the readiness reads: why the pose is unknown (None: it is not), and the mode it runs."""

    lost: str | None
    mode: object


class ZerosHolderLike(Protocol):
    """The machine's zeros refusal: the flags Enable reads (host/rtclient/machine.py power), None when the zeros are trusted."""

    zeros_unverified: str | None

    @property
    def lost(self) -> str | None: ...
    def motor_supply(self) -> str | None: ...


class SessionLike(Protocol):
    """The live session the readiness reads (host/served/realsession.py): its machine status, machine's zeros, host, runner."""

    machine: ZerosHolderLike
    host: HostLike
    runner: RunnerLike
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
    camera: str = "none"  # none | idle | opening | live | stale | dead | slow  (idle, opening: a camd camera a ball run opens, host/served/realsensor.py)
    camera_why: str | None = None  # why it is dead, None when it is not
    tilt_cap: float | None = None  # deg, the Balance cone of this ball (the twin's), None: not known
    tilt_why: str | None = None  # why the cap cannot be read (modectx.tilt_cap's reason), when it cannot
    planner: bool = False  # the twin (plan and lag fit) is built
    zero: ZeroFact | None = None  # where the encoders' zero came from (the readiness shows it: zero_fact)
    zeros: str | None = (
        None  # the machine's zeros refusal (host/rules/zeros.py), the same text Enable gives; None: trusted
    )
    level_stale: str | None = (
        None  # why the stored IMU level no longer stands (imuid.DEPENDS), or None: it stands, or none is stored
    )
    turns_proven: bool = (
        False  # doubted, but the whole turns are proven: a move home is let through (zeros.PROVEN_ACTIONS)
    )
    delivery: str | None = (
        None  # why no motion can be planned on the delivery measurement (the planner's own refusal, delivery_fault), or None
    )
    unread: str | None = (
        None  # a read that failed (the calibration file, the session): every mode that needs it is refused with this error
    )


def _missing(code: str, why: str | None = None) -> Missing:
    assert code in CODES, code
    return {"code": code, "why": why or CODES[code], "hint": None}


def _zeros_blocker(snap: Snapshot) -> list[Missing]:
    """The zeros refusal as the mode's first blocker when the zeros are doubted (its hint: the remedy command); none when trusted."""
    if snap.zeros is None:
        return []
    out = _missing("zeros", snap.zeros)
    out["hint"] = REMEDIES[DOUBT][1]
    return [out]


def _power_why(snap: Snapshot) -> str:
    """What leads to `on`: the supply's switch first when it is off (Enable is refused until then)."""
    return (
        "the motor supply is off: Motor on, then Enable"
        if snap.motor == "off"
        else f"the machine is {snap.power}: Enable it first"
    )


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


def _level_blocker(snap: Snapshot, mode: str) -> Missing | None:
    """Balance's stale-level refusal: the stored level was fitted through zeros the store replaced (imuid.DEPENDS). Only Balance reads it."""
    if mode != "balance" or snap.level_stale is None:
        return None
    stale = _missing("imu_level", snap.level_stale)
    stale["hint"] = "uv run python -m host.client cal recalibrate"
    return stale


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
    if stale := _level_blocker(snap, mode):
        out.append(stale)
    if mode in RUNS:
        return out
    spec = MODES.get(mode)  # (an unknown mode needs nothing here: its refusal is the caller's)
    if (
        spec is not None and "camera" in spec.needs and snap.camera not in ("live", "idle", "opening")
    ):  # only a mode that uses it (modereg needs): Stream never does
        why = f"camera is {snap.camera}" + ("" if snap.camera_why is None else f": {snap.camera_why}")
        out.append(_missing("camera", "this hub has no camera" if snap.camera == "none" else why))
    if mode in TILT_MODES and snap.tilt_cap is None:
        out.append(_missing("tilt_cap", snap.tilt_why or None))
    if not snap.planner:
        out.append(_missing("planner"))
    return out


def _mode_view(snap: Snapshot, mode: str) -> ModeView:
    miss = missing(snap, mode)
    return {"ok": not miss, "tiltCapDeg": snap.tilt_cap if mode in TILT_MODES and not miss else None, "missing": miss}


class SpecLike(Protocol):
    kind: str


class LiveLike(Protocol):
    """The served session the readiness reads (host/served/reallive.py RealLive): its spec, its session (None: none up)."""

    spec: SpecLike
    session: SessionLike | None


def snapshot(live: LiveLike) -> Snapshot:
    """What the rules read off `live` (its spec's kind, its session). Never raises: anything not readable makes its rule refuse.
    A live with no spec (None) is an unknown kind, refused; a session that is not up is None, and every rule refuses."""
    spec = live.spec  # None: an unknown kind, refused (not raised)
    kind: str | None = None if spec is None else spec.kind
    kind = kind if kind in ("emu", "real") else None
    if kind is None:
        return Snapshot(kind=None)
    snap = Snapshot(kind=kind, delivery=delivery_fault())
    s: SessionLike | None = live.session
    if s is None:
        return snap
    try:
        return _session_snapshot(snap, s)
    except Exception as e:  # noqa: BLE001 a read that fails is the machine's refusal, with its error: never a default power (off) blamed
        return replace(snap, unread=f"{type(e).__name__}: {e}")


def _session_snapshot(snap: Snapshot, s: SessionLike) -> Snapshot:
    """The session's facts and the calibration's (read by _calibration); raises on a read that fails (snapshot says why)."""
    doc = _calibration()
    twin: Sequence[TiltPlant] | None = s._twin  # the built twin; None before the first Balance, not a lazy build
    cap, why = _cap(twin)
    sensor = s.runner.sensor
    return replace(
        snap,
        power=s.status().state,
        motor=None
        if s.machine.lost is not None
        else s.machine.motor_supply(),  # (a link that is down: the last word is stale)
        lost=s.host.lost,
        busy=_busy(s),
        camera="none" if sensor is None else sensor.state,
        camera_why=None if sensor is None else sensor.fault,
        planner=twin is not None,
        tilt_cap=cap,
        tilt_why=why,
        zero=zero_fact(doc),
        level_stale=imucal.trim_why(doc, _history()),
        zeros=s.machine.zeros_unverified,
        turns_proven=trust_of(s.machine) is ZeroTrust.WHOLE_TURNS,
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


_cal_memo: dict[Path, tuple[object, dict]] = {}  # the calibration's read, by its file's identity
_cal_lock = threading.Lock()


def _calibration() -> dict:
    """The calibration file (its object), read again only when the file changed (core/fileid.py: the readiness reads it every frame).
    Raises when it cannot be read."""
    path = paths.calibration_path()
    key = fileid.identity(path)
    with _cal_lock:
        hit = _cal_memo.get(path)
    if hit is not None and hit[0] == key:
        return hit[1]
    doc = CalStore(path).read()
    with _cal_lock:
        _cal_memo[path] = (key, doc)
    return doc


_hist_memo: dict[Path, tuple[object, list]] = {}  # the calibration's history, by its file's identity (as _cal_memo)


def _history() -> list:
    """The calibration file's history entries, read again only when the file changed (the stale-level judgement reads it every frame)."""
    path = paths.calibration_path()
    key = fileid.identity(path)
    with _cal_lock:
        hit = _hist_memo.get(path)
    if hit is not None and hit[0] == key:
        return hit[1]
    entries = CalStore(path).history()
    with _cal_lock:
        _hist_memo[path] = (key, entries)
    return entries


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


def report(live: LiveLike, revs: Revisions) -> Readiness:
    """The readiness document of `live`'s machine: every mode's ok, tilt cap and missing list, and the zero's provenance. Its rev is
    `revs`'s: it moves only when the content does."""
    snap = snapshot(live)
    modes = {m: _mode_view(snap, m) for m in MODES}
    content = {"kind": snap.kind, "rig": PLATFORM, "modes": modes, "zero": snap.zero}
    return {"rev": revs.stamp(content), "kind": snap.kind, "rig": PLATFORM, "modes": modes, "zero": snap.zero}


def require(snap: Snapshot, mode: str) -> None:
    """ValueError naming EVERY item `mode` misses on this machine, one line each (nothing changed); none missing: it may start."""
    if miss := missing(snap, mode):
        raise ValueError(f"mode {mode}: not ready:\n" + "\n".join(f"  {x['code']}: {x['why']}" for x in miss))
