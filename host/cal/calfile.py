"""calibration JSON: the ONE file the bring-up writes and the host reads (host/link/calmodel.py is its schema; docs/bringup.md "Runbook").

The host's own keys, at the top level, exactly as host/link/calmodel.py validates them (never a parallel copy):
  version   1
  legmap    legmap[leg] = the CAN address (1-6) of that leg        (step legmap)
  sign      sign[leg] = +1/-1, which way +q turns the leg          (step legmap)
  turns     turns[leg] = whole crank turns the boot is off         (step homing)
  zero      zero[leg] = the encoders' zero error, crank rad        (step zero: Cal.zero, Host.cal); `zero_cov` its 6x6
The four are derived from the steps' sections whenever those exist, and `host.link.calmodel.validate` runs on them at every save
(a step whose result would not validate fails its gate, naming the field). The rest is the bring-up's own and the host
ignores it: `can`, `leg_map` (address -> leg, as measured), `homing` (the landing: H5's `landing_deg` and `landing_spread_deg`, deg; turn margins), `vision_zero`,
`servo`, `latency`, `camera`, `ball` ({name: law}), `validation`; `meta` (host/link/calmodel.py's free-form) says who/when.
`steps` is the provenance: per step the status, `seq` (a counter, so "after" never depends on a clock), when, the run
files it read, the estimator version, the gate's checks and the numbers. A step is STALE when something it was fitted
on was redone after it (`DEPENDS`) or the host wrote a field it produced after it did (`PRODUCES`: a rezero); `status` says which.
Every write goes through host/cal/calstore.py (CalFile has no save of its own): a rev, a snapshot, a lock, and a Conflict when the host wrote a
field this step is about to write.
"""

from __future__ import annotations

import copy
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from host.cal.calrules import HOST_KEYS
from host.cal.calstore import CalStore, Conflict

# the step list is host/cal/bringup_steps.py (the one definition); STEPS is its id tuple under the name the callers know
from host.cal.bringup_steps import DEPENDS, PRODUCES, STEP_IDS as STEPS
from host.link.calmodel import CALIB_VERSION
from host.link.calmodel import FIELDS, CalibrationError, validate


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
        v = (
            float(value)
            if isinstance(value, (int, float, np.floating, np.integer)) and not isinstance(value, bool)
            else value
        )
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
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=5
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--", "ident", "host", "balance"],
            capture_output=True,
            text=True,
            timeout=5,
        ).stdout.strip()
        return f"ident@{sha or 'unknown'}{'+dirty' if dirty else ''}"
    except (OSError, subprocess.SubprocessError):
        return "ident@unknown"


def _plain(x):
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, dict):
        return {k: _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_plain(v) for v in x]
    return x


def _derived(sections: dict) -> tuple[str, ...]:
    """The host keys `derive_host` takes from these sections (what the write must not overwrite behind another writer's back)."""
    return (
        *(("legmap", "sign") if sections.get("leg_map") else ()),
        *(("turns",) if "turns" in sections.get("homing", {}) else ()),
        *(("zero",) if "zero" in sections else ()),
    )


def _measured(d: dict, *keys: str) -> None:
    """Note which of host/link/calmodel.py's four fields a step measured (meta.measured). Only a record."""
    meta = d.setdefault("meta", {})
    have = meta.get("measured")
    meta["measured"] = sorted(
        {*(have if isinstance(have, (list, tuple)) else ()), *keys}
    )  # (felix's file has `measured: false`)


def derive_host(d: dict, sections: dict) -> str | None:
    """Fill host/link/calmodel.py's fields in `d` from the sections of ONE outcome (leg_map -> legmap, sign; homing.turns -> turns; zero); once the file
    has all four, validate them there. -> None, or host.cal.calib's message (what is wrong and which step makes it)."""
    if lm := sections.get("leg_map"):
        legmap, sign = [0] * 6, [0] * 6
        for a, (leg, sg) in enumerate(zip(lm["leg_of_address"], lm["sign_of_address"], strict=True)):
            if 0 <= leg < 6:
                legmap[leg], sign[leg] = a + 1, int(sg)
        d["legmap"], d["sign"] = legmap, sign
        _measured(d, "legmap", "sign")
    if "turns" in sections.get("homing", {}):
        d["turns"] = [int(k) for k in sections["homing"]["turns"]]
        _measured(d, "turns")
    if "zero" in sections:
        _measured(d, "zero")
    if not all(k in d for k in FIELDS):
        return None
    try:
        validate({k: d[k] for k in ("version", *FIELDS)})
    except CalibrationError as e:
        return str(e)
    return None


class CalFile:
    """The bring-up's view of calibration JSON: read once, written ONLY through host/cal/calstore.py (one writer; a rev and a snapshot per write).
    `seen` holds, per host key, the host_writes rev this object last saw: a host writer that changed a key a step is about to write since then is a Conflict."""

    def __init__(self, path, kind: str, geom: dict | None = None) -> None:
        self.path = Path(path)
        self.store = CalStore(self.path, geom)
        self.data: dict = self.store.read() or {
            "version": CALIB_VERSION,
            "kind": kind,
            "created": _now(),
            "meta": {"by": "ident.bringup", "kind": kind},
            "steps": {},
            "seq": 0,
        }
        self.rev: int = self.data.get("rev", 0)
        # per host key: the host_writes rev this object has seen. A write of its own refreshes only the keys it changed, so another
        # writer's change to a key is never hidden by an unrelated record that moved the whole file's rev.
        self.seen: dict[str, int] = {
            k: int(v.get("rev", 0)) for k, v in self.data.get("host_writes", {}).items() if k in HOST_KEYS
        }
        if self.data.get("version") != CALIB_VERSION:
            raise ValueError(
                f"{self.path}: not a bring-up calibration (version {self.data.get('version')!r}, this code reads {CALIB_VERSION})"
            )
        if (
            "steps" not in self.data
        ):  # (the version is this code's: the file is missing its steps, the record of each bring-up step; issue #239)
            raise ValueError(
                f"{self.path}: not a bring-up calibration (no 'steps' key: the file has no bring-up steps)"
            )
        # a stated kind other than this run's is refused; a file that states none (the host's writers, calstore, never set it: issue #312) claims nothing
        if (have := self.data.get("kind", kind)) != kind:
            raise ValueError(f"{self.path} is a {have} calibration, this is a --{kind} run: one file never mixes them")

    def _write(self, actor: str, reason: str, fn, *, guard=(), geom: dict | None = None) -> None:
        """One store update. A file that is not there yet starts from this object's own document (whatever was set in memory is in it).
        `guard` = the host keys fn writes: Conflict if another writer changed one of them since this object last saw them; with none
        there is nothing to conflict on (the store's flock still keeps the write from losing another one)."""

        def seeded(d: dict) -> None:
            if not d:
                d.update(copy.deepcopy(self.data))
            self._guard(d, guard)
            fn(d)

        store = self.store if geom is None else CalStore(self.path, geom)
        self.data = store.update(actor, reason, seeded, create=True)
        self.rev = self.data["rev"]
        for k, w in self.data.get("host_writes", {}).items():
            if k in HOST_KEYS and w.get("rev") == self.rev:  # (this write's own host keys)
                self.seen[k] = self.rev

    def _guard(self, d: dict, keys: tuple[str, ...]) -> None:
        hw = d.get("host_writes", {})
        hit = [k for k in keys if hw.get(k, {}).get("rev", 0) > self.seen.get(k, 0)]
        if hit:
            by = hw[hit[0]]["actor"]
            raise Conflict(
                f"calibration changed on disk by {by} (now rev {d.get('rev', 0)}; this writer loaded rev {self.rev}; {', '.join(hit)})",
                "rev",
                d.get("rev", 0),
                self.rev,
                hit,
                by,
            )

    def record(self, step: str, out: Outcome, mode: str, geom: dict | None = None) -> None:
        """Store a step's outcome: provenance, then the sections. A failed gate stores the failure and no sections. The host's four fields come
        from THIS outcome's sections only: what the host wrote since (a rezero's turns) is never recomputed from older sections."""
        sections = {k: _plain(v) for k, v in out.sections.items()} if out.ok else {}

        def fn(d: dict) -> None:
            snapshot = copy.deepcopy(d)
            if out.ok:
                d.update(sections)
                if problem := derive_host(d, sections):
                    out.check("host/link/calmodel.py accepts the file", problem, "valid", False)
                    d.clear()
                    d.update(snapshot)
            d["seq"] = d.get("seq", 0) + 1
            d["steps"][step] = _plain(
                {
                    "status": "done" if out.ok else "failed",
                    "seq": d["seq"],
                    "at": _now(),
                    "mode": mode,
                    "runs": out.runs,
                    "estimator": version(),
                    "values": out.values,
                    "gate": {"ok": out.ok, "checks": [asdict(c) for c in out.checks]},
                    "rev": d.get("rev", 0) + 1,
                    "input_rev": self.rev,
                }
            )

        self._write(f"bringup:{step}", f"record {step}", fn, guard=_derived(sections), geom=geom)

    def set_section(self, key: str, value: Any, actor_suffix: str) -> None:
        """Replace one bring-up section that is not a step's record (the servo's dry runs), through the store."""

        def fn(d: dict) -> None:
            d[key] = _plain(value)

        self._write(f"bringup:{actor_suffix}", f"set {key}", fn)

    def status(self, step: str) -> str:
        """todo | done | failed | stale. Stale: something it was fitted on was redone after it (DEPENDS), or the HOST wrote a field it produced
        (PRODUCES) after it did: a rezero supersedes homing's turns and the levels' zero; a later bring-up step does not."""
        s = self.data["steps"].get(step)
        if s is None:
            return "todo"
        if s["status"] == "failed":
            return "failed"
        for dep in DEPENDS[step]:
            t = self.data["steps"].get(dep)
            if t is None or t["status"] != "done" or t["seq"] > s["seq"]:
                return "stale"
        for k in PRODUCES.get(step, ()):
            w = self.data.get("host_writes", {}).get(k)
            if w and w["rev"] > s.get("rev", 0) and not w["actor"].startswith("bringup:"):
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
