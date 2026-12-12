"""The real machine's ladder: what each stage needs and what its trial must show, the scale each run may take, and
the evidence of passed trials on disk (`ladder JSON`, sp2.ladder/1). A stage opens on the real machine only from evidence of a
real machine's trial; emulator evidence lives in its own file, and an emulator run never opens a real stage. The thresholds are the
bring-up proposal, not yet confirmed: this file is the one place the program reads them from.

Graded stages run at a ladder of scales (FIRST_SCALE, then RUNG × the largest that passed, up to 1); the others run at FIRST_SCALE.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from core import durable, fileid
from host.cal.calfile import Check
from host.contract.modereg import MODES

FIRST_SCALE = 0.25  # the dry-run ladder (docs/bringup.md §3): the first rung, always allowed
RUNG = 1.6  # each rung may be this many times the largest scale this server session has run to its end
TOP = 1.0  # a graded stage is passed at this scale
EST_MARGIN_MM = 20.0  # mm: S2's estimate stays this far inside the plate (and so a Balance target, host/served/realtarget.py)
S2_BALL_MM = 20.0  # mm: S2's ball stays this near where it should rest (chosen: under one ball radius; not yet confirmed)
SCHEMA = "sp2.ladder/1"


def max_scale(done: float) -> float:
    """The largest scale a run may have when `done` is the largest one this server session has run to its end (a Stop or a lost page is not)."""
    return min(1.0, max(FIRST_SCALE, RUNG * done) + 1e-9)


def scale_ok(scale: object, allowed: float, what: str, why: str = "") -> float:
    """`scale` as a run's (a number in (0, allowed]): the one check every start makes (a mode, a script, a trial). ValueError says the
    allowance: `what` names the run, `why` follows the allowance (its stage, its rung)."""
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or not 0 < scale <= allowed + 1e-12:
        raise ValueError(f"{what}: scale {scale!r}: the ladder allows at most {allowed:.3g}{why}")
    return float(scale)


class Summary(TypedDict):
    """What a stage's checks read: a trial's summary (host/safety/trialmeter.py Meter.summary)."""

    ended: str
    tier: str
    secs: float
    dev_mm: float
    roll_deg: float
    pitch_deg: float
    overrun: float
    lost: bool
    seen_frac: float
    lost_resets: int
    est_margin_mm: float
    off_mm: float


class CheckEntry(TypedDict):
    """One check as the evidence keeps it (Check's fields)."""

    name: str
    value: float | str | bool | None
    limit: str
    ok: bool


def _c(name: str, value: float | str | bool | None, limit: str, ok: object) -> Check:
    return Check(name, value, limit, bool(ok))


S1_MIN_SECS = 10.0  # s: the shortest trial that counts (its checks read the second half of a trial this long)


def _trial_checks(s: Summary) -> list[Check]:
    """Every stage's: ended done, at least S1_MIN_SECS, no overrun, no lost reading."""
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("secs", s["secs"], f">= {S1_MIN_SECS:g} s", s["secs"] >= S1_MIN_SECS),
        _c("overrun", s["overrun"], "<= 0.5 %", s["overrun"] <= 0.005),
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
    """S2 (a ball): judged by the ball, not the plate, which stands off home by whatever tilt holds the ball (a base that is not
    level, friction). Seen in >= 80 % of the samples after the first sighting, no LOST reset after it, and over the second half
    the estimate at least EST_MARGIN_MM inside the plate and within S2_BALL_MM of where it should rest."""
    return _trial_checks(s) + [
        _c("seen after first sight", s["seen_frac"], ">= 0.80", s["seen_frac"] >= 0.8),
        _c("LOST resets after sight", s["lost_resets"], "0", s["lost_resets"] == 0),
        _c("estimate inside the plate", s["est_margin_mm"], f">= {EST_MARGIN_MM:g} mm", s["est_margin_mm"] >= EST_MARGIN_MM),
        _c("ball from target", s["off_mm"], f"<= {S2_BALL_MM:g} mm", s["off_mm"] <= S2_BALL_MM),
    ]


@dataclass(frozen=True)
class Stage:
    name: str
    graded: bool  # runs at a ladder of scales (True) or at FIRST_SCALE (False)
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
            n: {"graded": st.graded, "done": lad.done(n, sig), "allowed": lad.allowed(n, sig), "passed": lad.passed(n, sig)} for n, st in STAGES.items()
        },
    }


_loaded: dict[Path, tuple[tuple[int, int, int], list[Entry]]] = {}  # store -> (its file's identity, its entries), the parse _load reuses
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
            fcntl.flock(lk, fcntl.LOCK_EX)  # (the server and a script may both add: one at a time, each rewriting the whole file)
            entries = self._load()
            entries.append(ev.to_dict())
            durable.replace_file(self.store, json.dumps({"schema": SCHEMA, "entries": entries}, indent=1, sort_keys=True).encode())

    def _ok(self, stage: str, sig: str) -> list[Entry]:
        return [e for e in self._load() if e["stage"] == stage and e["sig"] == sig and e["machine"] == self.machine and e["ok"]]

    def done(self, stage: str, sig: str) -> float:
        """The largest scale of a passed trial of `stage` under this signature (0.0: none)."""
        return max((float(e["scale"]) for e in self._ok(stage, sig)), default=0.0)

    def allowed(self, stage: str, sig: str) -> float:
        """The scale a run of `stage` may take now: a ladder rung for a graded stage, FIRST_SCALE for the others."""
        return max_scale(self.done(stage, sig)) if STAGES[stage].graded else FIRST_SCALE

    def passed(self, stage: str, sig: str) -> bool:
        """A graded stage: passed at the top scale. Any other: one passed trial."""
        if STAGES[stage].graded:
            return self.done(stage, sig) >= TOP
        return bool(self._ok(stage, sig))
