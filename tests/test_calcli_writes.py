"""The calibration file's offline writers never replace a rev they did not read: calcli restore takes the rev `status` showed, and
every calcli write is refused while a hub holds the serial port (core/owner.py); the boardcal lens write is conditioned on the rev
read before its fit."""

import json
import os
import time

import pytest

from core import owner
from host.cal import boardcal as BC
from host.cal import boardstore as BS
from host.cal import calcli, calib
from host.cal.calstore import CalStore, Conflict

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))


def _hub_holds_the_port() -> None:
    """A live process other than this one holds the serial port (its note names it)."""
    owner.SERIAL.path().parent.mkdir(parents=True, exist_ok=True)
    owner.SERIAL.path().write_text(json.dumps({"pid": os.getppid(), "label": "host.server real:/dev/x", "device": "/dev/x",
                                               "since": time.time(), "git": None}))


def test_restore_refuses_a_rev_the_caller_did_not_read(tmp_path, capsys):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    CalStore(path).update("host:rezero", "moved on", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))  # rev 2, not seen by the operator
    rc = calcli.main(["--path", str(path), "restore", "1", "--by", "agent", "--reason", "back", "--expect-rev", "1"])
    assert rc == 2 and "calibration changed" in capsys.readouterr().err  # Conflict: rev 2 would be replaced unseen
    assert CalStore(path).read()["rev"] == 2 and CalStore(path).read()["turns"] == [0, 1, -2, 0, 0, 4]


def test_restore_at_the_rev_it_read_goes_through(tmp_path):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    CalStore(path).update("host:rezero", "moved on", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))  # rev 2
    assert calcli.main(["--path", str(path), "restore", "1", "--by", "agent", "--reason", "back", "--expect-rev", "2"]) == 0
    doc = CalStore(path).read()
    assert doc["rev"] == 3 and doc["turns"] == GOOD["turns"]


def test_every_calcli_write_is_refused_while_a_hub_holds_the_port(tmp_path, capsys):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    _hub_holds_the_port()
    rig = tmp_path / "rig.json"
    rig.write_text("{}", encoding="utf-8")
    refused = [
        ["restamp", "--by", "agent"],
        ["restore", "1", "--by", "agent", "--reason", "r", "--expect-rev", "1"],
        ["trim-discard", "--by", "agent"],
        ["adopt", "--by", "agent"],
    ]
    for argv in refused:
        assert calcli.main(["--path", str(path), "--rig", str(rig), *argv]) == 2, argv
    err = capsys.readouterr().err
    assert "write through the hub (calrun.restore) or stop it" in err  # restore has a hub route
    assert err.count("stop the hub first") == 3  # restamp, trim-discard, adopt have none
    assert CalStore(path).read()["rev"] == 1  # nothing was written
    assert calcli.main(["--path", str(path), "status"]) == 0  # reads stay free


def test_a_dead_owner_note_does_not_block_a_write(tmp_path):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)
    owner.SERIAL.path().parent.mkdir(parents=True, exist_ok=True)
    owner.SERIAL.path().write_text(json.dumps({"pid": 2**22 + 7, "label": "gone", "device": "/dev/x", "since": 0, "git": None}))
    assert calcli.main(["--path", str(path), "trim-discard", "--by", "agent"]) == 0


def test_adopt_takes_in_the_foreign_file_the_operator_reviewed(tmp_path):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    path.write_text(json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 4]}), encoding="utf-8")  # a program without the store rewrites it (no rev)
    assert calcli.main(["--path", str(path), "adopt", "--by", "agent"]) == 0
    doc = CalStore(path).read()
    assert doc["rev"] == 2 and doc["turns"] == [0, 1, -2, 0, 0, 4]


def test_adopt_refuses_a_file_that_changed_between_the_review_and_the_adopt(tmp_path, monkeypatch, capsys):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    path.write_text(json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 4]}), encoding="utf-8")  # the foreign content the operator reviews
    shown = calcli._print_diff

    def review_then_another_write(d: dict) -> None:
        shown(d)  # the operator reads the diff of what the file holds
        path.write_text(json.dumps({**GOOD, "turns": [0, 1, -2, 0, 0, 5]}), encoding="utf-8")  # an unseen write lands before the adopt
    monkeypatch.setattr(calcli, "_print_diff", review_then_another_write)
    assert calcli.main(["--path", str(path), "adopt", "--by", "agent"]) == 2
    assert "changed since it was reviewed" in capsys.readouterr().err
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert "rev" not in doc and doc["turns"] == [0, 1, -2, 0, 0, 5]  # the unseen content was not taken in


def test_lens_write_refuses_a_rev_that_moved_during_the_fit(tmp_path):
    store = CalStore(tmp_path / "cal.json", fullsync=False)
    BC.write_lens(store, {"quality": "good"}, "a", "t0", 0)  # rev 1: creates the store
    store.update(BS.ACTOR["lens"], "another lens", lambda d: BS.set_lens(d, {"quality": "warn"}, {"status": "done"}))  # rev 2
    with pytest.raises(Conflict) as e:
        BC.write_lens(store, {"quality": "good"}, "b", "t1", 1)  # the fit began at rev 1: refused, nothing written
    assert e.value.kind == "rev" and store.read()["rev"] == 2
    BC.write_lens(store, {"quality": "good"}, "b", "t2", 2)  # the rev the fit began at: goes through
    assert store.read()["rev"] == 3 and store.read()["lens"] == {"quality": "good"}
