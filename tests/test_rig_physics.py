"""core/rig.py physics is the one definition of the rig's fields a computed product is keyed on (#948): its wiring and prose are
not among them, so editing them keeps every built product; any other field's change makes them again."""

from __future__ import annotations

import copy
import json

import pytest

from core.rig import physics
from host.machine import timing
from source import provenance
from space import cleartables

LEG = {"index": 0, "motor_id": 1, "joints": [{"point": [1, 2, 3]}], "lower": -1.0, "upper": 1.0, "pivot": [0, 0, 0]}
LEG |= {
    "crank_len": 30.0,
    "rod_len": 120.0,
    "check": 0.0,
    "bodies": {"crank": ["a"]},
    "drive": "d",
    "mount": "m",
    "plate_holes": [1],
}
RIG = {
    "chain": ["A"],
    "bodies": ["crank"],
    "note": "prose",
    "frame": ["f"],
    "platform": {"center": [0, 0, 0]},
    "legs": [LEG],
}
RIG |= {
    "camera": {"fps": 60},
    "imu": {"r_mm": [1, 2, 3]},
    "crank_extension": -3.0,
    "crank_hub": "arm.step",
    "gearbox": {"ratio": 16.0},
}


def _hashes(rig: dict, tmp_path, monkeypatch) -> tuple:
    """(the input records' and caches' hash, the clearance tables' signature, the delivery's term) of `rig`."""
    path = tmp_path / "rig.json"
    path.write_text(json.dumps(rig, indent=1))
    for name in ("stewart.xml", "servo.json"):
        (tmp_path / name).write_text("{}")
    monkeypatch.setattr(cleartables, "mesh_key", lambda: "meshes")
    monkeypatch.setattr(timing, "load", lambda _: ({}, None))
    return (
        provenance.content(path),
        cleartables.signature(rig, {"parts": []}, 1.5),
        timing.timing(tmp_path)["files"]["web/assets/rig.json"],
    )


def test_wiring_and_prose_keep_every_hash(tmp_path, monkeypatch):
    other = copy.deepcopy(RIG)
    other["note"] = "another sentence"
    other["legs"][0]["motor_id"] = 4
    assert _hashes(other, tmp_path, monkeypatch) == _hashes(RIG, tmp_path, monkeypatch)
    assert (
        physics(RIG)["legs"][0].keys() == LEG.keys() - {"motor_id"} and RIG["legs"][0]["motor_id"] == 1
    )  # the rig itself is not changed


FIELDS = (
    [(k,) for k in RIG if k not in ("note", "legs")]
    + [("legs", 0, k) for k in LEG if k != "motor_id"]
    + [("a_field_added_later",)]
)


@pytest.mark.parametrize("field", FIELDS, ids=lambda f: ".".join(map(str, f)))
def test_any_other_field_moves_every_hash(field, tmp_path, monkeypatch):
    other = copy.deepcopy(RIG)
    at = other
    for k in field[:-1]:
        at = at[k]
    at[field[-1]] = "changed"
    before, after = _hashes(RIG, tmp_path, monkeypatch), _hashes(other, tmp_path, monkeypatch)
    assert all(a != b for a, b in zip(before, after, strict=True)), (before, after)
