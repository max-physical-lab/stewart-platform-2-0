"""The hub's port claim (PortClaim.claim / release) and the guard that reads its marker beside the calibration.

A claim's marker and the serial note carry one token each. A release removes only its own. The guard: a valid marker whose process is live
refuses; one whose process is gone, or reused by another process (a different start time), does not. A corrupt marker (not JSON, no token, a
malformed pid or `started`) is cleared when the serial note names no live holder, and refuses (naming the path) when it does. A failed claim
leaves nothing behind. Real files and real processes; the guard is not mocked."""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time

import psutil
import pytest

from core import owner, paths
from host.link import calmodel
from host.cal.calstore import CalStore, Conflict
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


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


def _cal(tmp_path):
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    return path


def _write(path) -> None:
    """A calibration write the guard may refuse: rev + 1 when it lands."""
    CalStore(path).update("host:rezero", "moved on", lambda d: d.update(turns=[0, 1, -2, 0, 0, 4]))


def _note(pid: int, started, token: str = "t-other") -> dict:
    return {
        "pid": pid,
        "label": "host.server other",
        "device": "/dev/x",
        "since": time.time(),
        "started": started,
        "token": token,
        "git": None,
    }


def _live_child() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])


def _write_serial_note(note: dict) -> None:
    owner.SERIAL.path().parent.mkdir(parents=True, exist_ok=True)
    owner.SERIAL.path().write_text(json.dumps(note))


# ---- the claim and its release ----


def test_each_claim_has_its_own_token_and_a_release_removes_only_its_own(tmp_path):
    path = _cal(tmp_path)
    marker = CalStore(path).port.held_path()
    a = CalStore(path).port.claim("/dev/x", "host.server A")
    b = CalStore(path).port.claim(
        "/dev/x", "host.server B"
    )  # this process's newer claim takes over the marker and the note
    assert a != b and json.loads(marker.read_text())["token"] == b and (owner.read() or {}).get("token") == b
    CalStore(path).port.release(a)  # the older claim's release: a no-op for the newer one
    assert json.loads(marker.read_text())["token"] == b and (owner.read() or {}).get("token") == b
    CalStore(path).port.release(b)
    assert not marker.exists() and owner.read() is None


def test_the_marker_and_the_note_carry_the_process_start_time(tmp_path):
    path = _cal(tmp_path)
    token = CalStore(path).port.claim("/dev/x", "host.server A")
    try:
        note = json.loads(CalStore(path).port.held_path().read_text())
        assert note["token"] == token and note["started"] == psutil.Process().create_time()
    finally:
        CalStore(path).port.release(token)


def test_a_failed_marker_write_leaves_no_claim_and_no_temporary_file(tmp_path, monkeypatch):
    path = _cal(tmp_path)
    real_replace = os.replace

    def failing_replace(src, dst):
        if str(dst).endswith(".held"):
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        CalStore(path).port.claim("/dev/x", "host.server A")
    assert owner.read() is None  # the claim's note is let go with the failed marker
    assert not [p for p in path.parent.iterdir() if ".held" in p.name]  # neither the marker nor its temporary file
    assert not [p for p in paths.run_dir().iterdir() if p.name.startswith(".")]  # nor a temporary note


# ---- liveness (owner.alive): the start time, never the wall clock; malformed means dead ----


def test_a_live_holder_refuses_even_when_its_since_is_far_in_the_past(tmp_path):
    """A wall-clock step backwards (or a since the clock disagrees with) must not make a live hub look dead: only the start time decides."""
    path = _cal(tmp_path)
    child = _live_child()
    marker = CalStore(path).port.held_path()
    try:
        started = psutil.Process(child.pid).create_time()
        marker.write_text(json.dumps({**_note(child.pid, started), "since": started - 10**6}))
        with pytest.raises(Conflict) as e:
            _write(path)
        assert e.value.kind == "held"
    finally:
        marker.unlink(missing_ok=True)
        child.kill()
        child.wait()


def test_a_marker_whose_process_is_gone_does_not_refuse(tmp_path):
    path = _cal(tmp_path)
    child = _live_child()
    started = psutil.Process(child.pid).create_time()
    child.kill()
    child.wait()  # the process is gone
    CalStore(path).port.held_path().write_text(json.dumps(_note(child.pid, started)))
    _write(path)  # allowed
    assert CalStore(path).rev() == 2


def test_a_marker_whose_pid_was_reused_by_another_start_time_does_not_refuse(tmp_path):
    """The pid is alive (the child), but the note's `started` is another process's start time: the note's writer is gone."""
    path = _cal(tmp_path)
    child = _live_child()
    marker = CalStore(path).port.held_path()
    try:
        started = psutil.Process(child.pid).create_time()
        marker.write_text(json.dumps(_note(child.pid, started - 1000)))  # a start time that is not this process's
        _write(path)  # allowed
        marker.write_text(json.dumps(_note(child.pid, started)))  # its own start time: alive, refuses
        with pytest.raises(Conflict) as e:
            _write(path)
        assert e.value.kind == "held"
    finally:
        marker.unlink(missing_ok=True)
        child.kill()
        child.wait()


def test_owner_alive_judges_a_malformed_note_as_no_live_owner():
    assert owner.alive({"pid": os.getpid()}) is True
    for bad in (
        {"pid": -1},
        {"pid": 0},
        {"pid": "7"},
        {"pid": True},
        {"pid": os.getpid(), "started": "x"},
        {"pid": os.getpid(), "started": True},
        {"pid": os.getpid(), "started": math.nan},
        {"pid": 10**30},
        {},
    ):
        assert owner.alive(bad) is False, bad


# ---- a corrupt marker: cleared when no serial note names a live holder, refuses otherwise ----


def _corrupt_markers(pid: int):
    base = _note(pid, psutil.Process().create_time())
    return {
        "not json": "{ not json",
        "pid -1": json.dumps({**base, "pid": -1}),
        "pid as text": json.dumps({**base, "pid": "7"}),
        "started as text": json.dumps({**base, "started": "x"}),
        "started NaN": json.dumps({**base, "started": math.nan}),  # (json writes NaN: not a finite number)
        "no token": json.dumps({k: v for k, v in base.items() if k != "token"}),
    }


@pytest.mark.parametrize("note_state", ["truncated", "a directory"])
def test_an_unreadable_serial_note_refuses_even_when_the_marker_is_corrupt(tmp_path, note_state):
    """The fail-open case: the marker is corrupt and the serial note cannot be read. The note may name a live holder, so the write is refused,
    the marker stays, and the refusal names the note's path (it is not read as no holder)."""
    path = _cal(tmp_path)
    marker = CalStore(path).port.held_path()
    marker.write_text("{ not json")
    note = owner.SERIAL.path()
    note.parent.mkdir(parents=True, exist_ok=True)
    if note_state == "truncated":
        note.write_text('{"pid": 12')  # a note cut short mid-write
    else:
        note.mkdir()  # (a read fails: it is a directory)
    try:
        with pytest.raises(Conflict) as e:
            _write(path)
        assert e.value.kind == "held" and str(note) in str(e.value)
        assert marker.exists() and CalStore(path).rev() == 1
    finally:
        marker.unlink(missing_ok=True)
        if note.is_dir():
            note.rmdir()
        else:
            note.unlink(missing_ok=True)


@pytest.mark.parametrize("name", ["not json", "pid -1", "pid as text", "started as text", "started NaN", "no token"])
def test_a_corrupt_marker_with_no_live_note_is_cleared_and_the_write_goes_through(tmp_path, capsys, name):
    path = _cal(tmp_path)
    marker = CalStore(path).port.held_path()
    marker.write_text(_corrupt_markers(os.getppid())[name])
    _write(path)  # allowed: the stale marker is removed
    assert not marker.exists() and CalStore(path).rev() == 2
    err = capsys.readouterr().err
    assert str(marker) in err and "stale hub marker" in err  # one line, naming the path and the content


@pytest.mark.parametrize("name", ["not json", "pid -1", "pid as text", "started as text", "started NaN", "no token"])
def test_a_corrupt_marker_with_a_live_note_refuses_and_names_the_path(tmp_path, name):
    path = _cal(tmp_path)
    child = _live_child()
    marker = CalStore(path).port.held_path()
    try:
        marker.write_text(_corrupt_markers(child.pid)[name])
        _write_serial_note(_note(child.pid, psutil.Process(child.pid).create_time()))  # a live holder: the serial note
        with pytest.raises(Conflict) as e:
            _write(path)
        assert (
            e.value.kind == "held" and str(marker) in str(e.value) and "host.server other" in str(e.value)
        )  # the path and the holder
        assert marker.exists() and CalStore(path).rev() == 1  # nothing cleared, nothing landed
    finally:
        marker.unlink(missing_ok=True)
        owner.SERIAL.path().unlink(missing_ok=True)
        child.kill()
        child.wait()
