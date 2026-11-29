"""The real machine's ladder (08 §4.4, §5): what each stage needs and what its trial must show, the scale each run may take, and
the evidence of passed trials on disk (`ladder.json`, sp2.ladder/1). A stage opens on the real machine only from evidence of a
real machine's trial; emulator evidence lives in its own file, and an emulator run never opens a real stage. The thresholds are a
proposal (08 §5, U8 to confirm): this file is the one place the program reads them from.

Graded stages run at a ladder of scales (FIRST_SCALE, then RUNG × the largest that passed, up to 1); the others run at FIRST_SCALE.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ident.calfile import Check

FIRST_SCALE = 0.25  # the dry-run ladder (docs/bringup.md §3): the first rung, always allowed
RUNG = 1.6  # each rung may be this many times the largest scale this server session has run to its end
TOP = 1.0  # a graded stage is passed at this scale
SCHEMA = "sp2.ladder/1"


def max_scale(done: float) -> float:
    """The largest scale a run may have when `done` is the largest one this server session has run to its end (a Stop or a lost page is not)."""
    return min(1.0, max(FIRST_SCALE, RUNG * done) + 1e-9)


def _c(name: str, value: Any, limit: str, ok: Any) -> Check:
    return Check(name, value, limit, bool(ok))


def _balance_checks(s: dict[str, Any]) -> list[Check]:
    """S1's trial: ended done, at least 10 s, the second half inside 1.0 mm and 0.3° of home, no overrun, no lost reading."""
    tilt = max(s["roll_deg"], s["pitch_deg"])
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("secs", s["secs"], ">= 10 s", s["secs"] >= 10),
        _c("xyz from home", s["dev_mm"], "<= 1.0 mm", s["dev_mm"] <= 1.0),
        _c("roll, pitch", tilt, "<= 0.3 deg", tilt <= 0.3),
        _c("overrun", s["overrun"], "<= 0.5 %", s["overrun"] <= 0.005),
        _c("lost", s["lost"], "none", not s["lost"]),
    ]


def s1_checks(s: dict[str, Any]) -> list[Check]:
    return _balance_checks(s)


def s2_checks(s: dict[str, Any]) -> list[Check]:
    """S1's, plus: the ball seen in >= 80 % of the samples after the first sighting, no LOST reset after it, and the estimate
    at least 20 mm inside the plate."""
    return _balance_checks(s) + [
        _c("seen after first sight", s["seen_frac"], ">= 0.80", s["seen_frac"] >= 0.8),
        _c("LOST resets after sight", s["lost_resets"], "0", s["lost_resets"] == 0),
        _c("estimate inside the plate", s["est_margin_mm"], ">= 20 mm", s["est_margin_mm"] >= 20),
    ]


def s3_checks(s: dict[str, Any]) -> list[Check]:
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("hand-off", s["handed"], ">= 1", s["handed"] >= 1),
        _c("ball held to the end", s["held_to_end"], "true", s["held_to_end"]),
    ]


def s4_checks(s: dict[str, Any]) -> list[Check]:
    """A proxy, not a measurement: the host's predicted landing within 300 mm (the retzone target)."""
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("hits", s["hits"], ">= 1", s["hits"] >= 1),
        _c("predicted landing", s["predicted_landing_mm"], "<= 300 mm", s["predicted_landing_mm"] <= 300),
    ]


def s5_checks(s: dict[str, Any]) -> list[Check]:
    need = 3 if s["tier"] == "bring-up" else 10
    return [
        _c("ended", s["ended"], "done", s["ended"] == "done"),
        _c("streak", s["streak"], f">= {need}", s["streak"] >= need),
    ]


@dataclass(frozen=True)
class Stage:
    name: str
    modes: frozenset[str]
    graded: bool  # runs at a ladder of scales (True) or at FIRST_SCALE (False)
    checks: Callable[[dict[str, Any]], list[Check]]  # the trial's pass conditions, over Meter.summary()


STAGES = {
    "S1": Stage("S1", frozenset({"balance"}), False, s1_checks),
    "S2": Stage("S2", frozenset({"balance"}), True, s2_checks),
    "S3": Stage("S3", frozenset({"catch"}), True, s3_checks),
    "S4": Stage("S4", frozenset({"return"}), False, s4_checks),
    "S5": Stage("S5", frozenset({"rally"}), False, s5_checks),
}


def stage_of(mode: str, camera: bool) -> str | None:
    """The stage a real machine's mode runs under: balance is S2 with a camera, S1 without one; None: not a ball mode."""
    if mode == "balance":
        return "S2" if camera else "S1"
    return next((name for name, st in STAGES.items() if mode in st.modes), None)


def signature(*parts: Any) -> str:
    """D7: the sha256 (16 hex) of the canonical JSON of what the evidence depends on (calibration, applied, rig)."""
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
    checks: list[dict[str, Any]]
    sig: str
    at: str
    run: str | None = None
    rig_sha: str | None = None
    git: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def status(lad: Ladder, sig: str) -> dict[str, Any]:
    """What `ladder.status` answers (08 §P5.5): each stage's done scale, its allowance, whether it has passed, and the signature."""
    return {"sig": sig, "machine": lad.machine,
            "stages": {n: {"graded": st.graded, "done": lad.done(n, sig), "allowed": lad.allowed(n, sig), "passed": lad.passed(n, sig)}
                       for n, st in STAGES.items()}}


def _atomic(path: Path, doc: dict[str, Any]) -> None:
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=True))
    os.replace(tmp, path)


class Ladder:
    """The evidence in `store` (None: nothing is kept; every trial is then passed by nothing), for `machine`'s runs only."""

    def __init__(self, store: Path | None, machine: str):
        self.store, self.machine = store, machine

    def _load(self) -> list[dict[str, Any]]:
        if self.store is None or not self.store.exists():
            return []
        doc = json.loads(self.store.read_text())
        if doc.get("schema") != SCHEMA:
            raise ValueError(f"{self.store}: schema {doc.get('schema')!r}, this host reads {SCHEMA!r}")
        return doc["entries"]

    def add(self, ev: Evidence) -> None:
        if self.store is None:
            raise ValueError("no ladder store: the evidence has nowhere to go")
        self.store.parent.mkdir(parents=True, exist_ok=True)
        with open(self.store.with_name(self.store.name + ".lock"), "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)  # (the server and a script may both add: one at a time, each rewriting the whole file)
            entries = self._load()
            entries.append(ev.to_dict())
            _atomic(self.store, {"schema": SCHEMA, "entries": entries})

    def _ok(self, stage: str, sig: str) -> list[dict[str, Any]]:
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
