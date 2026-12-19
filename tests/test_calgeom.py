"""The geometry stamp (host/link/calgeom.py geom_of) as the writers keep it: a trim stamps it, a writer with no rig drops it, restore brings back
the rev's own, and `calcli restamp --by NAME` stamps the rig's."""

import json

import numpy as np
from dataclasses import replace

from host.tools import calcli
from host.cal import calib
from host.link import calgeom
from host.link import calmodel
from host.cal.calstore import CalStore
from host.calrun import caltrim
from tests.livestub import host_stub, session_stub
from core.rig import rig_of
from tests.calfixtures import seed_cal

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}
GEOM_A = {
    "ratio": 16.0,
    "crank_len_mm": [68.8] * 6,
    "pivot": [[0.0, 0.0, 0.0]] * 6,
    "lower": [[0.0, 0.0, 0.0]] * 6,
    "rig_sha": "a",
}
GEOM_B = {**GEOM_A, "crank_len_mm": [108.6] * 6, "rig_sha": "b"}


def saved(path) -> None:
    seed_cal(calmodel.validate(GOOD), path)  # rev 1: no stamp


def test_a_trim_stamps_the_geometry(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    saved(path)
    session = session_stub(calib=calib.load(path), geom=GEOM_A, host=host_stub(cal=np.array([0.01, 0, 0, 0, 0, 0])))
    caltrim.save_snapshot(session, "trim id1 +0.1", {"source": "test"})
    doc = CalStore(path).read()
    assert doc["geom"] == GEOM_A and doc["zero"][0] == 0.01


def test_a_writer_with_no_rig_drops_the_stamp(tmp_path):
    path = tmp_path / "cal.json"
    saved(path)
    calib.write_host(
        replace(calib.load(path), turns=(0, 1, -2, 0, 0, 4)), ("turns",), "host:rezero", "stamped", path, geom=GEOM_A
    )
    assert CalStore(path).read()["geom"] == GEOM_A
    calib.write_host(
        replace(calib.load(path), zero=(0.0,) * 6), ("zero",), "host:trim", "no rig", path
    )  # (the stamp would now lie)
    doc = CalStore(path).read()
    assert "geom" not in doc and doc["zero"] == [0.0] * 6
    assert calgeom.check_geom(doc, rig_of()) == [
        "no geometry stamp: the file was not made against a rig (check `host.tools.calcli status` for crank_len; the first real write stamps it)"
    ]


def test_restore_brings_back_the_geometry_of_its_rev(tmp_path):
    path = tmp_path / "cal.json"
    saved(path)
    calib.write_host(
        replace(calib.load(path), turns=(0, 1, -2, 0, 0, 4)), ("turns",), "host:rezero", "A", path, geom=GEOM_A
    )  # rev 2
    CalStore(path, GEOM_B).update("cal:restamp", "B", lambda d: None)  # rev 3: restamped to the other rig
    CalStore(path).restore(
        2, "cal:restore", "back", expect_rev=3
    )  # rev 4: the numbers of rev 2 with the geometry they were made for
    doc = CalStore(path).read()
    assert doc["turns"] == [0, 1, -2, 0, 0, 4] and doc["geom"] == GEOM_A


def test_restamp_stamps_the_rig(tmp_path):
    path = tmp_path / "cal.json"
    saved(path)
    rig = tmp_path / "rig.json"
    rig.write_text(json.dumps(rig_of()), encoding="utf-8")
    assert (
        calcli.main(["--path", str(path), "--rig", str(rig), "restamp", "--by", "agent"]) == 0
    )  # (no terminal, no typed rev)
    assert CalStore(path).read()["geom"] == calgeom.geom_of(rig_of())
