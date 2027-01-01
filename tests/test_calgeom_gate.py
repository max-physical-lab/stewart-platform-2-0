"""The real machine's calibration gate (host/session/machsel.py gate): a file that loads opens the real machine, a store file included, with no
human step in between; a file stamped for another geometry is refused (host/link/calgeom.py), naming both values."""

import copy
import json

import numpy as np
import pytest

from host.served import sessionopen
from host.link import calgeom
from host.cal import calib
from host.calrun import rezero
from host.session import machsel
from host.cal.calstore import CalStore
from tests.emufix import SCALE, powered
from core.rig import rig_of

REAL = machsel.parse("real:/dev/null")
FELIX = {
    "version": 1,
    "legmap": [1, 2, 3, 4, 5, 6],
    "sign": [1] * 6,
    "turns": [0, -1, -1, -1, 0, -1],
    "zero": [0.01, -0.02, 0.0, 0.0, 0.0, 0.0],
    "current_ma": [3000] * 6,
    "meta": {"measured": False, "note": "sign NOT measured (+1 assumed)"},
}


def flat(tmp_path):
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(FELIX))
    return path


def rig_at(crank: float | None = None, shift: float = 0.0) -> dict:
    """rig JSON (the assets: crank 108.6 mm) with a change: every crank's length `crank`, and leg 0's pivot moved `shift` mm in x."""
    r = copy.deepcopy(rig_of())
    for leg in r["legs"]:
        if crank is not None:
            leg["crank_len"] = crank
    r["legs"][0]["pivot"][0] += shift
    return r


def stamped(tmp_path, rig: dict):
    """A store file whose geometry stamp is `rig`'s (calcli restamp)."""
    path = flat(tmp_path)
    CalStore(path, calgeom.geom_of(rig)).update("cal:restamp", "stamp the geometry", lambda d: None)
    return path


def test_a_file_made_by_hand_and_a_store_file_open_the_real_machine(tmp_path):
    """2026-11-30: Confirm landing wrote the flat file through the store (two host:rezero revs) and the hub refused to open the machine until
    a person signed it off. There is no sign-off: whatever loads, opens."""
    path = flat(tmp_path)
    assert machsel.gate(REAL, path) is not None  # made by hand
    c = calib.load(path)
    calib.write_host(c, ("turns",), "host:rezero", "landing", path)  # the store writes it
    assert "rev" in CalStore(path).read() and machsel.gate(REAL, path) is not None


def test_geom_mismatch_refused(tmp_path):
    path = stamped(tmp_path, rig_at(crank=108.6))
    with pytest.raises(
        machsel.MachineRefused, match=r"\[geom_mismatch\]"
    ) as e:  # the oscar rig (68.8) against felix's stamp (108.6)
        machsel.gate(REAL, path, rig_at(crank=68.8))
    assert "108.6" in str(e.value) and "68.8" in str(e.value)
    assert machsel.gate(REAL, path, rig_at(crank=108.6, shift=0.05)) is not None  # 0.05 mm is within the tolerance


def test_missing_stamp_warns(tmp_path):
    g = machsel.gate(REAL, flat(tmp_path), rig_at())  # no stamp: a warning, not a refusal
    assert g is not None and any("no geometry stamp" in w for w in g.warnings)


def test_geom_detects_crank_rest_deg(tmp_path):
    path = stamped(tmp_path, rig_at())
    moved = rig_at()
    moved["legs"][0]["lower"][1] += 1.0  # crank_rest_deg moved the lower joint; the crank length did not
    with pytest.raises(machsel.MachineRefused, match=r"\[geom_mismatch\].*lower"):
        machsel.gate(REAL, path, moved)


def test_rezero_stamps_geom(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"plant": "crude", "seed": 3}), prepare=False
    )
    try:
        s.clock.sleep(5.0)  # booted: off
        s.geom = calgeom.geom_of(rig_of())
        before = s.machine.status().q.copy()
        rezero.rezero(s, before + np.array([2, 0, 0, 0, 0, 0]) * rezero.TURN, [0])
        assert CalStore(tmp_path / "cal.json").read()["geom"] == calgeom.geom_of(rig_of())
    finally:
        s.close()
