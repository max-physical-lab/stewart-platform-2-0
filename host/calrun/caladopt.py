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
    profile = r.get("profile", "board")
    said = f"{profile} stamp lag {r['tau'] * 1e3:.1f} +- {r['sd'] * 1e3:.1f} ms (lamp, {name}); the camera applies it at its next open"

    def put(d: dict) -> None:
        got = {
            "tau": r["tau"],
            "tau_use": r["tau"],
            "sd": r["sd"],
            "n": r["n"],
            "method": "lamp",
            "record": name,
            "at": stamp,
        }
        if profile == "ball":
            d["latency"] = {**(d.get("latency") or {}), "ball": got}
        else:  # (the ball head's own measurement stays)
            d["latency"] = got | {k: v for k, v in (d.get("latency") or {}).items() if k == "ball"}

    return "ident:lamp", said, put


def _drift(fitted: dict, now: dict) -> list[str]:
    """What the level's record was fitted through that the store no longer holds: the calibration keys the IMU section depends on, and the mount's own
    matrix and accelerometer gain (the level is measured through both)."""
    from host.cal import imuid  # lazy: scipy

    keys = [k for k in imuid.DEPENDS if fitted.get(k) != now.get(k)]
    a, b = fitted.get(imucal.KEY) or {}, now.get(imucal.KEY) or {}
    if a.get("A") != b.get("A") or (a.get("accel") or {}).get("k") != (b.get("accel") or {}).get("k"):
        keys.append("imu mount")
    return keys


def _level(r: dict, name: str, stamp: str):
    if r["why"]:
        raise ValueError("the level did not pass its gate: " + "; ".join(r["why"]))
    x, y = r["level_deg"]
    head = paths.imu_dir(name) / "header.json"
    if not head.is_file():
        raise ValueError(
            f"no header.json beside the level record {name}: it cannot say what it was fitted through (imurec level records it again)"
        )
    fitted = json.loads(head.read_text())["store"]

    def put(d: dict) -> None:
        if imucal.KEY not in d:
            raise ValueError(f"no `{imucal.KEY}` section: identify the mount first (imurec calibrate)")
        if moved := _drift(
            fitted, d
        ):  # (a level fitted through zeros or a mount the store has left is not the plate's level now, #817)
            raise ValueError(
                f"the level {name} was fitted through rev {fitted.get('rev')} but {', '.join(moved)} changed since (now rev {d.get('rev')}): measure it again (imurec level)"
            )
        imucal.put_level(d[imucal.KEY], r, name, stamp)

    return imucal.ACTOR, f"base level {x:+.2f}° {y:+.2f}° (roll, pitch to command to be level), from {name}", put


def _lever(name: str) -> list[float] | None:
    """The lever arm (mm) the campaign's report measured: `imuana NAME` writes report.json, whose lever fit is the one place r_mm is measured."""
    p = paths.imu_dir(name) / "report.json"
    if not p.is_file():
        return None
    lever = json.loads(p.read_text()).get("lever")
    return None if lever is None else [float(x) for x in lever["r_mm"]]


def _imu(r: dict, name: str, stamp: str):
    def put(d: dict) -> None:
        measured = _lever(
            name
        )  # the campaign's lever; else the stored one, kept (the tilt watch refuses while none is stored)
        r_mm = measured if measured is not None else (d.get(imucal.KEY) or {}).get("r_mm")
        d[imucal.KEY] = imucal.section_of_identity(r, name, stamp, r_mm)  # (ValueError: its gate)

    return imucal.ACTOR, f"imu calibration (identification) from {name}", put


def adopt(store: CalStore, kind: str, name: str, who: str | None, client: str) -> str:
    """The record `name` of `kind` into `store` as one rev: what was stored. ValueError: no such record, or it did not pass."""
    actor, said, put = {"latency": _latency, "level": _level, "imu": _imu}[kind](
        _record(RECORDS[kind](name)), name, time.strftime("%Y-%m-%dT%H:%M:%S")
    )
    new = store.update(actor, said, put, origin=origin_of(actor, verb="calrun.adopt", who=who, client=client))
    return f"rev {new.get('rev')}: {said}"
