"""The geometry stamp (host/calsign.py geom_of) as the writers keep it: a trim stamps it, a writer with no rig drops it, restore brings back
the rev's own, and a restamp is the operator's act (a terminal and the typed rev, like a sign-off)."""

import io
import json
import sys
from dataclasses import replace

from host import calcli, calib, calsign
from host.calstore import CalStore
from host import calverbs
from host.realtwin import rig_of

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}
GEOM_A = {"ratio": 16.0, "crank_len_mm": [68.8] * 6, "pivot": [[0.0, 0.0, 0.0]] * 6, "lower": [[0.0, 0.0, 0.0]] * 6, "rig_sha": "a"}
GEOM_B = {**GEOM_A, "crank_len_mm": [108.6] * 6, "rig_sha": "b"}


def saved(path) -> None:
    calib.save(calib.validate(GOOD), path)  # rev 1: no stamp


def test_a_trim_stamps_the_geometry(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    saved(path)
    calverbs._save_zero(calib.load(path), (0.01, 0.0, 0.0, 0.0, 0.0, 0.0), "trim id1 +0.1", GEOM_A)  # (in range: the file's zero)
    doc = CalStore(path).read()
    assert doc["geom"] == GEOM_A and doc["zero"][0] == 0.01


def test_a_writer_with_no_rig_drops_the_stamp(tmp_path):
    path = tmp_path / "cal.json"
    saved(path)
    calib.write_host(replace(calib.load(path), turns=(0, 1, -2, 0, 0, 4)), ("turns",), "host:rezero", "stamped", path, geom=GEOM_A)
    assert CalStore(path).read()["geom"] == GEOM_A
    calib.write_host(replace(calib.load(path), zero=(0.0,) * 6), ("zero",), "host:trim", "no rig", path)  # (the stamp would now lie)
    doc = CalStore(path).read()
    assert "geom" not in doc and doc["zero"] == [0.0] * 6
    assert calsign.check_geom(doc, rig_of()) == ["no geometry stamp: the file was not made against a rig (check `host.calcli status` "
                                                              "for crank_len; the first real write stamps it)"]


def test_restore_brings_back_the_geometry_of_its_rev(tmp_path):
    path = tmp_path / "cal.json"
    saved(path)
    calib.write_host(replace(calib.load(path), turns=(0, 1, -2, 0, 0, 4)), ("turns",), "host:rezero", "A", path, geom=GEOM_A)  # rev 2
    CalStore(path, GEOM_B).update("cal:restamp", "B", lambda d: None)  # rev 3: restamped to the other rig
    CalStore(path).restore(2, "cal:restore", "back")  # rev 4: the numbers of rev 2 with the geometry they were made for
    doc = CalStore(path).read()
    assert doc["turns"] == [0, 1, -2, 0, 0, 4] and doc["geom"] == GEOM_A


def test_restamp_needs_a_terminal_and_the_typed_rev(tmp_path, monkeypatch, capsys):
    class Tty(io.StringIO):
        def isatty(self):
            return True
    path = tmp_path / "cal.json"
    saved(path)
    rig = tmp_path / "rig.json"
    rig.write_text(json.dumps(rig_of()), encoding="utf-8")
    args = ["--path", str(path), "--rig", str(rig), "restamp", "--by", "the operator"]
    monkeypatch.setattr(sys, "stdin", io.StringIO("1\n"))  # no terminal: refused whatever is typed
    assert calcli.main(args) == 2 and "restamp_needs_tty" in capsys.readouterr().err
    assert "geom" not in CalStore(path).read()
    monkeypatch.setattr(sys, "stdin", Tty("99\n"))  # a terminal, but not the rev shown
    assert calcli.main(args) == 2 and "restamp_needs_tty" in capsys.readouterr().err
    assert "geom" not in CalStore(path).read()
    monkeypatch.setattr(sys, "stdin", Tty("1\n"))
    assert calcli.main(args) == 0
    assert CalStore(path).read()["geom"] == calsign.geom_of(rig_of())
