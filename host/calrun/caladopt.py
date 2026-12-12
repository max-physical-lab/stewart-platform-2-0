"""calrun.adopt: the hub stores a measurement the system made itself. The hub holds the calibration (host/cal/heldmarker.py), so it is
the writer: the measuring tool leaves its record in the state dir and asks. The numbers never pass through whoever asks, and a
record that did not pass its own gate is refused.

    kind     measured by               what it stores
    latency  ident.camlatency lamp     the camera's stamp lag
    level    imurec level              the base's lean against gravity (and the accelerometer's bias)
    imu      imurec calibrate          the plate IMU's mount, gains, biases and level
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from core import paths
from host.cal import imucal
from host.cal.calstore import CalStore, origin_of

KINDS = ("latency", "level", "imu")
RECORDS = {
    "latency": lambda n: paths.board_dir() / n / "latency.json",
    "level": lambda n: paths.imu_dir(n) / "level.json",
    "imu": lambda n: paths.imu_dir(n) / "identity.json",
}


def _record(p: Path) -> dict:
    if not p.is_file():
        raise ValueError(f"no record {p}")
    return json.loads(p.read_text())


def _latency(r: dict, name: str, stamp: str):
    if r["verdict"].startswith("STOP"):
        raise ValueError(f"the measurement said {r['verdict']}")
    said = f"stamp lag {r['tau'] * 1e3:.1f} +- {r['sd'] * 1e3:.1f} ms (lamp, {name}); the camera applies it at its next open"

    def put(d: dict) -> None:
        d["latency"] = {"tau": r["tau"], "tau_use": r["tau"], "sd": r["sd"], "n": r["n"], "method": "lamp", "record": name, "at": stamp}

    return "ident:lamp", said, put


def _level(r: dict, name: str, stamp: str):
    if r["why"]:
        raise ValueError("the level did not pass its gate: " + "; ".join(r["why"]))
    x, y = r["level_deg"]

    def put(d: dict) -> None:
        if imucal.KEY not in d:
            raise ValueError(f"no `{imucal.KEY}` section: identify the mount first (imurec calibrate)")
        imucal.put_level(d[imucal.KEY], r, name, stamp)

    return imucal.ACTOR, f"base level {x:+.2f}° {y:+.2f}° (roll, pitch to command to be level), from {name}", put


def _imu(r: dict, name: str, stamp: str):
    def put(d: dict) -> None:
        d[imucal.KEY] = imucal.section_of_identity(r, name, stamp, (d.get(imucal.KEY) or {}).get("r_mm"))  # (ValueError: its gate)

    return imucal.ACTOR, f"imu calibration (identification) from {name}", put


def adopt(store: CalStore, kind: str, name: str, who: str | None, client: str) -> str:
    """The record `name` of `kind` into `store` as one rev: what was stored. ValueError: no such record, or it did not pass."""
    actor, said, put = {"latency": _latency, "level": _level, "imu": _imu}[kind](_record(RECORDS[kind](name)), name, time.strftime("%Y-%m-%dT%H:%M:%S"))
    new = store.update(actor, said, put, origin=origin_of(actor, verb="calrun.adopt", who=who, client=client))
    return f"rev {new.get('rev')}: {said}"
