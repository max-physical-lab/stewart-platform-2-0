"""The calibration file's offline writers never replace a rev they did not read: calcli restore takes the rev `status` showed, and
every calcli write is refused while a hub holds the serial port (core/owner.py); the boardcal lens write is conditioned on the rev
read before its fit."""

import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from core import owner, paths
from host import machsel
from host.cal import boardcal as BC
from host.cal import boardstore as BS
from host.cal import calcli, calib
from host.cal.calstore import CalStore, Conflict
from host.link import relink as relink_mod
from host.opening import Opening
from host.served import realbuild
from host.served.reallive import RealLive
from host.served.realsession import Session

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


REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")


def _calcli_in_another_process(path, *argv) -> subprocess.CompletedProcess:
    """calcli as an operator's shell runs it: its own process (in this one the note's pid would be its own, which calcli allows)."""
    return subprocess.run([sys.executable, "-m", "host.cal.calcli", "--path", str(path), *argv], cwd=paths.ROOT, capture_output=True,
                          text=True, timeout=120)


def test_a_calcli_write_during_the_hubs_session_open_is_refused_and_the_claim_is_released(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    seen: dict = {}

    def open_refuses(cls, spec, *a, **kw):  # Session.open: the gate has read the calibration, the port is not open yet
        seen["calcli"] = _calcli_in_another_process(path, "trim-discard", "--by", "agent")
        seen["note"] = owner.read()
        raise machsel.MachineRefused("no calibration for this rig")

    claims, real_claim = [], owner.claim

    def counted(device, label):
        claims.append(device)
        real_claim(device, label)

    monkeypatch.setattr(Session, "open", classmethod(open_refuses))
    monkeypatch.setattr(owner, "claim", counted)
    monkeypatch.setattr(machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(realbuild, "rig_of", lambda: {})
    monkeypatch.setattr(realbuild.realwarm, "models", lambda rig, rate: None)
    with pytest.raises(machsel.MachineRefused):
        realbuild.build(machsel.MachineSpec("real", None, "D6B0C1"), Opening(), lambda m: None, None)
    assert seen["calcli"].returncode == 2 and "held by host.server" in seen["calcli"].stderr  # refused while the hub's claim stood
    assert seen["note"] is not None and seen["note"]["pid"] == os.getpid()  # the hub's own claim, taken before the open
    assert claims == ["/dev/cu.usbmodem9"]  # claimed once, before the open
    assert owner.read() is None  # the failed open let the port go
    assert _calcli_in_another_process(path, "trim-discard", "--by", "agent").returncode == 0  # the write is allowed again


def test_the_relink_claims_before_each_open_and_releases_a_refused_try(tmp_path, monkeypatch):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    fresh = SimpleNamespace(machine=SimpleNamespace(), close=lambda stop=True: None)
    refused: list = []

    def open_then_ready(cls, spec, *a, **kw):  # the first try is refused, the second opens
        refused.append(_calcli_in_another_process(path, "trim-discard", "--by", "agent").returncode)
        if len(refused) == 1:
            raise machsel.MachineRefused("the G474 is not ready")
        return fresh

    claims, releases = [], []
    real_claim, real_release = owner.claim, owner.release
    monkeypatch.setattr(owner, "claim", lambda device, label: (claims.append(device), real_claim(device, label)))
    monkeypatch.setattr(owner, "release", lambda: (releases.append(1), real_release()))
    monkeypatch.setattr(Session, "open", classmethod(open_then_ready))
    monkeypatch.setattr(machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(relink_mod, "BACKOFF", (0.01, 0.02))
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, keep_label=False: None)  # (the fake session has no runner)
    live = RealLive(Session.absent("no USB device with serial 'D6B0C1' is plugged in"), machsel.parse("real:sn:D6B0C1"), {}, lambda m: None, None, 1.0)
    try:
        relink_mod.Relink(live, live.spec)._run()
        assert refused == [2, 2]  # refused during both opens: the claim stood then
        assert claims == ["/dev/cu.usbmodem9", "/dev/cu.usbmodem9"]  # one claim per try, none leaked
        assert releases == [1]  # the refused try let go; the adopted session keeps the note
        assert live.session is fresh and live.spec.device == "/dev/cu.usbmodem9"
    finally:
        owner.release()
