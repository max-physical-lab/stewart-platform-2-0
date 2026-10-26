"""calibration.json: the one file the bring-up writes and the host reads (docs/bringup.md "Runbook").

Layout (SCHEMA 1). Top level, what the host needs, as plain keys:
  can_map        address -> leg (6 ints): the firmware's table (the user signs it off: `leg_map.confirmed`)
  direction      address -> sign of +q on its leg (6 of ±1)
  homing_offsets the encoders' zero error per crank, rad (ident/calibrate.py Cal.zero: Host.cal); `zero_cov` its 6×6
and the rest by section: `can`, `leg_map`, `homing` (landing cranks, turn counts, the H5 result), `level`, `servo`,
`latency`, `camera`, `ball` ({name: law}), `rally` (the tennis ball and the wall), `validation`, `placeholders`.
`steps` is the provenance: per step the status, `seq` (a counter, so "after" never depends on a clock), when, the run
files it read, the estimator version, the gate's checks and the numbers. A step is STALE when something it was fitted
on was redone after it (`DEPENDS`); `status` says which.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = 1
STEPS = ("can", "h5", "legmap", "homing", "level", "servo", "latency", "camera", "level-final", "ball", "rally", "validate")
DEPENDS = {"can": (), "h5": ("can",), "legmap": ("can",), "homing": ("can", "h5"), "level": ("homing",),
           "servo": ("level",), "latency": ("level",), "camera": ("level", "latency"),
           "level-final": ("servo", "latency", "camera"), "ball": ("level-final",), "rally": ("ball", "camera"),
           "validate": ("level-final", "servo", "latency", "ball")}


@dataclass
class Check:
    """One line of a gate: `value` against `limit` (`ok`), a hard gate or a warning (`warn`: reported, does not fail)."""
    name: str
    value: float | str | None
    limit: str
    ok: bool
    warn: bool = False
    note: str = ""


@dataclass
class Outcome:
    """What a step's analysis gives: its checks, its numbers (stored under steps.<id>.values), the data sections it fills
    (merged into the file's top level) and what the human does next."""
    checks: list[Check] = field(default_factory=list)
    values: dict = field(default_factory=dict)
    sections: dict = field(default_factory=dict)
    runs: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(c.ok or c.warn for c in self.checks)

    def check(self, name, value, limit: str, ok: bool, warn: bool = False, note: str = "") -> None:
        v = float(value) if isinstance(value, (int, float, np.floating, np.integer)) and not isinstance(value, bool) else value
        self.checks.append(Check(name, v, limit, bool(ok), warn, note))

    def under(self, name, value, limit, warn_at: float | None = None, note: str = "") -> None:
        """value <= limit is a pass; if `warn_at` is given, limit < value <= warn_at is a pass with a warning."""
        ok = value <= limit
        if not ok and warn_at is not None and value <= warn_at:
            self.check(name, value, f"<= {limit:g} (warn to {warn_at:g})", True, True, note)
        else:
            self.check(name, value, f"<= {limit:g}", ok, False, note)


class NeedsData(Exception):
    """The step needs a recording that is not there: the message says exactly what to record and where."""


def version() -> str:
    """The estimators' version: the repo's commit (+dirty) the analysis ran from."""
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "ident", "host", "balance"], capture_output=True, text=True,
                               timeout=5).stdout.strip()
        return f"ident@{sha or 'unknown'}{'+dirty' if dirty else ''}"
    except (OSError, subprocess.SubprocessError):
        return "ident@unknown"


def _plain(x):
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, (np.floating, np.integer)):
        return x.item()
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x


class CalFile:
    def __init__(self, path, kind: str = "sim") -> None:
        self.path = Path(path)
        self.data: dict = json.loads(self.path.read_text()) if self.path.exists() else \
            {"schema": SCHEMA, "kind": kind, "created": _now(), "steps": {}, "seq": 0}
        if self.data["schema"] != SCHEMA:
            raise ValueError(f"{self.path}: schema {self.data['schema']}, this code reads {SCHEMA}")
        if self.data["kind"] != kind:
            raise ValueError(f"{self.path} is a {self.data['kind']} calibration, this is a --{kind} run: one file never mixes them")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_plain(self.data), indent=1, sort_keys=True))
        tmp.replace(self.path)

    def record(self, step: str, out: Outcome, mode: str) -> None:
        """Store a step's outcome: provenance, then the sections. A failed gate stores the failure and no sections."""
        d = self.data
        d["seq"] += 1
        d["steps"][step] = {"status": "done" if out.ok else "failed", "seq": d["seq"], "at": _now(), "mode": mode,
                            "runs": out.runs, "estimator": version(), "values": out.values,
                            "gate": {"ok": out.ok, "checks": [asdict(c) for c in out.checks]}}
        if out.ok:
            for k, v in out.sections.items():
                d[k] = v
        self.save()

    def status(self, step: str) -> str:
        """todo | done | failed | stale."""
        s = self.data["steps"].get(step)
        if s is None:
            return "todo"
        if s["status"] == "failed":
            return "failed"
        for dep in DEPENDS[step]:
            t = self.data["steps"].get(dep)
            if t is None or t["status"] != "done" or t["seq"] > s["seq"]:
                return "stale"
        return "done"

    def next_step(self) -> str | None:
        for st in STEPS:
            if self.status(st) != "done":
                return st
        return None

    def get(self, key: str, default=None) -> Any:
        return self.data.get(key, default)

    def arr(self, *keys) -> np.ndarray:
        d = self.data
        for k in keys:
            d = d[k]
        return np.asarray(d, float)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
