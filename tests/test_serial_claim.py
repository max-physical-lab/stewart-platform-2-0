"""The hub's port claim (CalStore.claim_serial / release_serial): the marker beside the calibration and the port's note carry one token per
claim, and a release removes only its own. An unreadable or corrupt marker refuses the write and names its path. A marker whose process is
gone, or whose pid was reused by a later process (core/owner.alive), does not refuse. A failed claim leaves nothing behind. Real files and
real processes; the guard is not mocked."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import psutil
import pytest

from core import owner, paths
from host.cal import calib
from host.cal.calstore import CalStore, Conflict

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


def _cal(tmp_path):
    path = tmp_path / "cal.json"
    calib.save(calib.validate(GOOD), path)  # rev 1
    return path


def _trim(path) -> None:
    """A calibration write the guard may refuse: rev + 1 when it lands."""
    CalStore(path).update("host:trim", "a trim waits", lambda d: d.update(trim_pending={"legs": [0]}))


def test_each_claim_has_its_own_token_and_a_release_removes_only_its_own(tmp_path):
    path = _cal(tmp_path)
    marker = CalStore(path).held_path()
    a = CalStore(path).claim_serial("/dev/x", "host.server A")
    b = CalStore(path).claim_serial("/dev/x", "host.server B")  # this process's newer claim takes over the marker and the note
    assert a != b and json.loads(marker.read_text())["token"] == b and (owner.read() or {}).get("token") == b
    CalStore(path).release_serial(a)  # the older claim's release: a no-op for the newer one
    assert json.loads(marker.read_text())["token"] == b and (owner.read() or {}).get("token") == b
    CalStore(path).release_serial(b)
    assert not marker.exists() and owner.read() is None


def test_the_marker_and_the_note_carry_the_process_start_time(tmp_path):
    path = _cal(tmp_path)
    token = CalStore(path).claim_serial("/dev/x", "host.server A")
    try:
        note = json.loads(CalStore(path).held_path().read_text())
        assert note["token"] == token and note["started"] == psutil.Process().create_time()
    finally:
        CalStore(path).release_serial(token)


def test_an_unreadable_marker_refuses_the_write_and_names_its_path(tmp_path):
    path = _cal(tmp_path)
    CalStore(path).held_path().write_text("{ not json")
    with pytest.raises(Conflict) as e:
        _trim(path)
    assert e.value.kind == "held" and str(CalStore(path).held_path()) in str(e.value)
    assert CalStore(path).rev() == 1  # nothing landed


def test_a_marker_without_a_token_is_corrupt_and_refuses(tmp_path):
    path = _cal(tmp_path)
    CalStore(path).held_path().write_text(json.dumps({"pid": os.getppid(), "label": "old writer", "since": time.time()}))
    with pytest.raises(Conflict) as e:
        _trim(path)
    assert e.value.kind == "held" and "corrupt" in str(e.value)


def test_a_marker_whose_process_is_gone_or_reused_does_not_refuse(tmp_path):
    """The pid is alive (the child), but the note is not its writer's: a reused pid started later than the note's `since`, or with another
    start time. The same live process, named by a note it wrote, refuses (its start time matches)."""
    path = _cal(tmp_path)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    marker = CalStore(path).held_path()
    try:
        started = psutil.Process(child.pid).create_time()
        base = {"pid": child.pid, "label": "host.server other", "device": "/dev/x", "token": "t-other", "git": None}
        marker.write_text(json.dumps({**base, "since": started - 1000, "started": started}))  # started after its since: reused
        _trim(path)
        marker.write_text(json.dumps({**base, "since": time.time(), "started": started - 500}))  # another start time: reused
        _trim(path)
        marker.write_text(json.dumps({**base, "since": started + 1, "started": started}))  # its own note: alive, refuses
        with pytest.raises(Conflict) as e:
            _trim(path)
        assert e.value.kind == "held"
    finally:
        marker.unlink(missing_ok=True)
        child.kill()
        child.wait()


def test_a_failed_marker_write_leaves_no_claim_and_no_temporary_file(tmp_path, monkeypatch):
    path = _cal(tmp_path)
    real_replace = os.replace

    def failing_replace(src, dst):
        if str(dst).endswith(".held"):
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        CalStore(path).claim_serial("/dev/x", "host.server A")
    assert owner.read() is None  # the claim's note is let go with the failed marker
    assert not [p for p in path.parent.iterdir() if ".held" in p.name]  # neither the marker nor its temporary file
    assert not [p for p in paths.run_dir().iterdir() if p.name.startswith(".")]  # nor a temporary note
