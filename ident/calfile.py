"""calibration.json: the ONE file the bring-up writes and the host reads (host/calib.py is its schema; docs/bringup.md "Runbook").

The host's own keys, at the top level, exactly as host/calib.py validates them (never a parallel copy):
  version   1
  legmap    legmap[leg] = the CAN address (1-6) of that leg        (step legmap; the user signs it off: `leg_map.confirmed`)
  sign      sign[leg] = +1/-1, which way +q turns the leg          (step legmap)
  turns     turns[leg] = whole crank turns the boot is off         (step homing)
  zero      zero[leg] = the encoders' zero error, crank rad        (steps level, level-final: Cal.zero, Host.cal); `zero_cov` its 6x6
The four are derived from the steps' sections whenever those exist, and `host.calib.validate` runs on them at every save
(a step whose result would not validate fails its gate, naming the field). The rest is the bring-up's own and the host
ignores it: `can`, `leg_map` (address -> leg, as measured), `homing` (landing cranks, margins, the H5 result), `level`,
`servo`, `latency`, `camera`, `ball` ({name: law}), `rally`, `validation`; `meta` (host/calib.py's free-form) says who/when.
`steps` is the provenance: per step the status, `seq` (a counter, so "after" never depends on a clock), when, the run
files it read, the estimator version, the gate's checks and the numbers. A step is STALE when something it was fitted
on was redone after it (`DEPENDS`); `status` says which.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

VERSION = 1  # host/calib.py's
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


class Refused(RuntimeError):
    """The host's own gate refused the machine (host/machsel.py): the flow reports it and does not get around it."""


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
            {"version": VERSION, "kind": kind, "created": _now(), "meta": {"by": "ident.bringup", "kind": kind}, "steps": {}, "seq": 0}
        if self.data.get("version") != VERSION or "steps" not in self.data:
            raise ValueError(f"{self.path}: not a bring-up calibration (version {self.data.get('version')!r}, this code reads {VERSION})")
        if self.data["kind"] != kind:
            raise ValueError(f"{self.path} is a {self.data['kind']} calibration, this is a --{kind} run: one file never mixes them")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")  # (host/calib.py's way: the host never reads half a file)
        try:
            with open(tmp, "w") as fh:
                fh.write(json.dumps(_plain(self.data), indent=1, sort_keys=True))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)

    def record(self, step: str, out: Outcome, mode: str) -> None:
        """Store a step's outcome: provenance, then the sections. A failed gate stores the failure and no sections."""
        d = self.data
        if out.ok:
            snapshot = copy.deepcopy(d)
            d.update({k: _plain(v) for k, v in out.sections.items()})
            if "zero" in out.sections:
                self._measured("zero")
            if problem := self.derive_host():
                out.check("host/calib.py accepts the file", problem, "valid", False)
                d.clear()
                d.update(snapshot)
        d["seq"] += 1
        d["steps"][step] = {"status": "done" if out.ok else "failed", "seq": d["seq"], "at": _now(), "mode": mode,
                            "runs": out.runs, "estimator": version(), "values": out.values,
                            "gate": {"ok": out.ok, "checks": [asdict(c) for c in out.checks]}}
        self.save()

    def derive_host(self) -> str | None:
        """Fill host/calib.py's four fields from the sections as far as they exist; once all four do, validate them there.
        -> None, or host.calib's message (what is wrong and which step makes it)."""
        from host.calib import CalibrationError, validate
        d = self.data
        lm = d.get("leg_map")
        if lm:
            legmap, sign = [0] * 6, [0] * 6
            for a, (leg, sg) in enumerate(zip(lm["leg_of_address"], lm["sign_of_address"], strict=True)):
                if 0 <= leg < 6:
                    legmap[leg], sign[leg] = a + 1, int(sg)
            d["legmap"], d["sign"] = legmap, sign
            self._measured("legmap", "sign")
        if "turns" in d.get("homing", {}):
            d["turns"] = [int(k) for k in d["homing"]["turns"]]
            self._measured("turns")
        if not all(k in d for k in ("legmap", "sign", "turns", "zero")):
            return None
        try:
            validate({k: d[k] for k in ("version", "legmap", "sign", "turns", "zero")})
        except CalibrationError as e:
            return str(e)
        return None

    def _measured(self, *keys: str) -> None:
        """Note which of host/calib.py's four fields a step measured (meta.measured). Once all four are, the operator's placeholder
        and its `signed_off` (host/calib.py: they described values that are gone) leave the file: it stands on its measurements."""
        meta = self.data.setdefault("meta", {})
        meta["measured"] = sorted({*meta.get("measured", []), *keys})
        if {"legmap", "sign", "turns", "zero"} <= set(meta["measured"]):
            meta.pop("placeholder", None)
            meta.pop("signed_off", None)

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
