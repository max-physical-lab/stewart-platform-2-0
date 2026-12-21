"""The real machine's ladder: what each stage's trial must show, the scale each run may take, and the evidence of judged
trials on disk (`ladder JSON`, sp2.ladder/1). The evidence is a record, not a gate: no stage waits for another's pass (#623); which
stages a deploy runs is --stage-max (host/session/modegate.py). Emulator evidence lives in its own file. The thresholds are the
bring-up proposal, not yet confirmed: this file is the one place the program reads them from.

A graded stage runs at any scale of the certified tilt cap (a run that names none: 1) and passes at 1; the others run at
FIRST_SCALE. No rungs between: a tilt too small to move the ball can pass nothing (REAL 2026-12-12: 3° held it for 28 s), and the
plate's motion is bounded by the crank's limits at any cap (control/feasible.py).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypedDict

from core import durable, fileid
from host.base.refused import is_number
from host.cal.calfile import Check
from host.contract.modereg import MODES

FIRST_SCALE = 0.25  # the scale of a stage that is not graded (docs/bringup.md §3)
TOP = 1.0  # a graded stage is passed at this scale
S2_BALL_MM = (
    20.0  # mm: S2's ball stays this near where it should rest (chosen: under one ball radius; not yet confirmed)
)
S2_HOLD_S = 3.0  # s it stays there on end (REAL 2026-12-12: runs pushed by hand held 4.5 and 6.0 s between pushes, a stuck ball 0 s)
SCHEMA = "sp2.ladder/1"


def scale_ok(scale: object, allowed: float, what: str, why: str = "") -> float:
    """`scale` as a run's (a number in (0, allowed]): the one check every start makes (a mode, a script, a trial). ValueError says the
    allowance: `what` names the run, `why` follows the allowance (its stage, its rung)."""
    if not is_number(scale) or not 0 < scale <= allowed + 1e-12:
        raise ValueError(f"{what}: scale {scale!r}: the ladder allows at most {allowed:.3g}{why}")
    return float(scale)


class Summary(TypedDict):
    """What a stage's checks read: a trial's summary (host/safety/trialmeter.py Meter.summary)."""

    ended: str
    secs: float
    dev_mm: float
    roll_deg: float
    pitch_deg: float
    overrun: float
    lost: bool
    seen_frac: float
    lost_resets: int
    held_s: float


class CheckEntry(TypedDict):
    """One check as the evidence keeps it (Check's fields)."""

    name: str
    value: float | str | bool | None
    limit: str
    ok: bool


def _c(name: str, value: float | str | bool | None, limit: str, ok: object) -> Check:
    return Check(name, value, limit, bool(ok))


# The share of host ticks that started a whole period or more late (host/served/rtrun.py `overruns`). It is a regression detector, not a control bound: the loop
# tolerates far more (a late tick delays one command by its lateness, <= 15 ms in every REAL run against the firmware's 250 ms hold; the camera it acts on is itself
# 10.6 +- 1.8 ms late), and the cost is not the lever (the balance law's frame() p50 0.07-0.10 ms, p99 0.3-0.45 ms, pose() p99 0.12-0.17 ms of the 1.25 ms period,
# #606; the late ticks are the OS's wake and the lock the camera thread holds). So the ceiling is the healthy floor and its spread: four REAL runs on felix,
# 0.487, 0.458, 0.605, 0.586 % (mean 0.534, sd 0.072), mean + 3 sd = 0.75 %. The former 0.5 % (no derivation, 7bc8e4657) failed two of the four.
OVERRUN_MAX = 0.0075


# The emulator's ceiling is far lower: there the late ticks are a loaded computer's, and its tracking suffers long before the real machine's healthy
# floor. About 20 emulated sweeps of ~4800 ticks (2026-12-13): at or below 0.19 % they agreed with one another; at 0.33, 0.40, 0.58 and 0.85 % they
# read 30 to 130 % high (one at 0.40 % did not). The real machine's own healthy runs sit at 0.46-0.61 %, so it keeps OVERRUN_MAX.
EMU_LATE_MAX = 0.002


def loop_health(loop: Mapping[str, Any] | None, machine: object) -> dict[str, Any]:
    """`{"loop": ...}` to merge into a run's score (`tracking.loop`): how the host loop kept time while it ran, and whether the run's tracking
    numbers count (`valid`): the share of ticks late or never run within the machine's ceiling (EMU_LATE_MAX, else OVERRUN_MAX). `valid` false:
    do not use them; true is not a proof, a load these counts do not show can still raise them (`load1` is kept beside them). `{}`: the run kept
    no loop counts."""
    if not loop or not loop.get("ticks") or "overruns" not in loop:  # (a tape from before the loop kept these)
        return {}
    # skipped None (a daemon recording: the daemon counts no never-run ticks, its loop ticks each wake and rebases) adds no term: the
    # share rests on the measured overruns, and None stays in the block below saying so.
    share = (loop["overruns"] + (loop.get("skipped") or 0)) / loop["ticks"]
    ceiling = EMU_LATE_MAX if str(machine).startswith("emu") else OVERRUN_MAX
    ok = share <= ceiling
    why = (
        None
        if ok
        else f"{share * 100:.2f} % of the host's ticks ran late or never (more than {ceiling * 100:g} %): the computer was loaded. Only the tracking numbers are in doubt (they may read high; the run's checks and `ok` are judged on their own): for usable numbers, run it again under another name"
    )
    return {
        "loop": {
            **{k: loop.get(k) for k in ("ticks", "overruns", "skipped", "max_ms", "load1")},
            "valid": ok,
            "why": why,
        }
    }


S1_MIN_SECS = 10.0  # s: the shortest trial that counts (its checks read the second half of a trial this long)


def _trial_checks(s: Summary) -> list[Check]:
    """Every stage's: ended done, at least S1_MIN_SECS, no overrun, no lost reading."""
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("secs", s["secs"], f">= {S1_MIN_SECS:g} s", s["secs"] >= S1_MIN_SECS),
        _c(
            "overrun", round(s["overrun"] * 100, 4), f"<= {OVERRUN_MAX * 100:g} %", s["overrun"] <= OVERRUN_MAX
        ),  # (the value in the limit's own unit: a fraction beside "%" read as passing)
        _c("lost", s["lost"], "none", not s["lost"]),
    ]


def s1_checks(s: Summary) -> list[Check]:
    """S1 (no camera, the plate holds home): the second half inside 1.0 mm and 0.3° of home."""
    tilt = max(s["roll_deg"], s["pitch_deg"])
    return _trial_checks(s) + [
        _c("xyz from home", s["dev_mm"], "<= 1.0 mm", s["dev_mm"] <= 1.0),
        _c("roll, pitch", tilt, "<= 0.3 deg", tilt <= 0.3),
    ]


def s2_checks(s: Summary) -> list[Check]:
    """S2 (a ball): judged by where the ball was seen, not by the plate, which stands off home by whatever tilt holds the ball (a
    base that is not level, friction), nor by the estimate, which runs off the plate while a hand hides the ball (#603). Seen in
    >= 80 % of the samples after the first sighting, no LOST reset after it, and in the second half held within S2_BALL_MM of where
    it should rest for S2_HOLD_S on end: a hand's push breaks the stretch, not the verdict; a ball not held never makes one."""
    return _trial_checks(s) + [
        _c("seen after first sight", s["seen_frac"], ">= 0.80", s["seen_frac"] >= 0.8),
        _c("LOST resets after sight", s["lost_resets"], "0", s["lost_resets"] == 0),
        _c(
            "ball held, 2nd half only: the pass mark (report score.held_s, the whole trial)",
            s["held_s"],
            f">= {S2_HOLD_S:g} s within {S2_BALL_MM:g} mm, in the second half",
            s["held_s"] >= S2_HOLD_S,
        ),
    ]


@dataclass(frozen=True)
class Stage:
    name: str
    graded: bool  # runs at any scale up to TOP (True) or at FIRST_SCALE (False)
    checks: Callable[[Summary], list[Check]]  # the trial's pass conditions, over Meter.summary()


STAGES = {
    "S1": Stage("S1", False, s1_checks),
    "S2": Stage("S2", True, s2_checks),
}


def stage_of(mode: str, camera: bool) -> str | None:
    """The stage a real machine's mode runs under: its modereg stage (host/contract/modereg.py), S2 instead of S1 with a camera; None: no stage."""
    stage = MODES[mode].stage if mode in MODES else None
    return "S2" if stage == "S1" and camera else stage


def signature(*parts: object) -> str:
    """The sha256 (16 hex) of the canonical JSON of what the evidence depends on (calibration, applied, rig)."""
    blob = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class Evidence:
    stage: str
    mode: str
    machine: str
    scale: float
    secs: float
    ended: str
    ok: bool
    checks: list[CheckEntry]
    sig: str
    at: str
    run: str | None = None
    rig_sha: str | None = None
    git: str | None = None

    def to_dict(self) -> Entry:
        return {
            "stage": self.stage,
            "mode": self.mode,
            "machine": self.machine,
            "scale": self.scale,
            "secs": self.secs,
            "ended": self.ended,
            "ok": self.ok,
            "checks": self.checks,
            "sig": self.sig,
            "at": self.at,
            "run": self.run,
            "rig_sha": self.rig_sha,
            "git": self.git,
        }


class Entry(TypedDict):
    """One line of the evidence file: an Evidence as its dict (Evidence.to_dict)."""

    stage: str
    mode: str
    machine: str
    scale: float
    secs: float
    ended: str
    ok: bool
    checks: list[CheckEntry]
    sig: str
    at: str
    run: str | None
    rig_sha: str | None
    git: str | None


def status(lad: Ladder, sig: str) -> dict[str, object]:
    """What `ladder.status` answers: each stage's done scale, its allowance, whether it has passed, and the signature."""
    return {
        "sig": sig,
        "machine": lad.machine,
        "stages": {
            n: {
                "graded": st.graded,
                "done": lad.done(n, sig),
                "allowed": lad.allowed(n, sig),
                "passed": lad.passed(n, sig),
            }
            for n, st in STAGES.items()
        },
    }


_loaded: dict[
    Path, tuple[tuple[int, int, int], list[Entry]]
] = {}  # store -> (its file's identity, its entries), the parse _load reuses
_loaded_lock = threading.Lock()


class Ladder:
    """The evidence in `store` (None: nothing is kept; every trial is then passed by nothing), for `machine`'s runs only."""

    def __init__(self, store: Path | None, machine: str):
        self.store, self.machine = store, machine

    def _load(self) -> list[Entry]:
        """The store's entries (a copy: the caller may change it). Parsed once per file identity (core/fileid.py): the readiness reads it
        every frame, and a file rewritten by add() or by anything else is read again."""
        if self.store is None:
            return []
        key = fileid.identity(self.store)
        if key is None:
            return []
        with _loaded_lock:
            hit = _loaded.get(self.store)
        if hit is not None and hit[0] == key:
            return list(hit[1])
        try:
            doc = json.loads(self.store.read_text())
        except ValueError as e:  # (the reason a readiness refusal shows names the file)
            raise ValueError(f"{self.store}: cannot be read ({e})") from e
        if doc.get("schema") != SCHEMA:
            raise ValueError(f"{self.store}: schema {doc.get('schema')!r}, this host reads {SCHEMA!r}")
        with _loaded_lock:
            _loaded[self.store] = (key, doc["entries"])
        return list(doc["entries"])

    def add(self, ev: Evidence) -> None:
        if self.store is None:
            raise ValueError("no ladder store: the evidence has nowhere to go")
        self.store.parent.mkdir(parents=True, exist_ok=True)
        with open(self.store.with_name(self.store.name + ".lock"), "w") as lk:
            fcntl.flock(
                lk, fcntl.LOCK_EX
            )  # (the server and a script may both add: one at a time, each rewriting the whole file)
            entries = self._load()
            entries.append(ev.to_dict())
            durable.replace_file(
                self.store, json.dumps({"schema": SCHEMA, "entries": entries}, indent=1, sort_keys=True).encode()
            )

    def _ok(self, stage: str, sig: str) -> list[Entry]:
        return [
            e
            for e in self._load()
            if e["stage"] == stage and e["sig"] == sig and e["machine"] == self.machine and e["ok"]
        ]

    def done(self, stage: str, sig: str) -> float:
        """The largest scale of a passed trial of `stage` under this signature (0.0: none)."""
        return max((float(e["scale"]) for e in self._ok(stage, sig)), default=0.0)

    def allowed(self, stage: str, sig: str) -> float:
        """The largest scale a run of `stage` may take: TOP for a graded stage, FIRST_SCALE for the others."""
        return TOP if STAGES[stage].graded else FIRST_SCALE

    def passed(self, stage: str, sig: str) -> bool:
        """A graded stage: passed at the top scale. Any other: one passed trial."""
        if STAGES[stage].graded:
            return self.done(stage, sig) >= TOP
        return bool(self._ok(stage, sig))
