"""The trial finish (round 7 review): an evidence write that fails is said to the page (never silence), the trial's signature and kind are
read under the runner's lock (a new trial may replace them at once), the level hold's file is saved when the trial is done, and a finish
still running at the shutdown is joined within FINISH_JOIN_S."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realmodes, reallive


def _live(emitted: list, since=None) -> Any:
    host = SimpleNamespace(mode=None, setpoint=None, t=1.0, trim=None)
    runner = SimpleNamespace(lock=threading.RLock(), since=since or (lambda mark: {"overruns": 0, "ticks": 1}), mark=lambda: 0)
    live: Any = object.__new__(reallive.RealLive)
    live.session = SimpleNamespace(host=host, runner=runner, mode="trial", log=SimpleNamespace(add=lambda *a, **k: None))
    live.trial = SimpleNamespace(over=lambda t: False, stage="S1", mode="balance", record=None)
    live.meter, live.trial_mark, live.trial_sig, live.hold_tap = None, 0, "sig", None
    live.completed, live.recording, live.started_by = 0.0, None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = SimpleNamespace(holder=None)
    live._out = emitted.append
    live._stop = None
    live._finishers = []
    return live


def test_a_failed_evidence_write_is_said_to_the_page_and_the_trial_still_ends(monkeypatch):
    """The review's probe: realmodes.finish raises ENOSPC. The page is told (an error, and the trial message with ok false): before, it got
    nothing, and only stderr had it."""
    emitted: list[dict] = []

    def full_disk(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(realmodes, "finish", full_disk)
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    live = _live(emitted)
    tr = SimpleNamespace(stage="S1", mode="balance", record="r9")
    realmodes.finish_trial(live, tr, None, "stopped", "sig", "real", 0.0, None, None, False)
    errors = [m for m in emitted if m["type"] == "error"]
    assert errors and "No space left on device" in errors[0]["message"], "the page was not told the evidence was lost"
    trials = [m for m in emitted if m["type"] == "trial"]
    assert trials and trials[0]["ok"] is False, "the trial did not end on the page"


def test_the_trial_signature_and_kind_are_read_under_the_lock(monkeypatch):
    """Nit (a): hold() reads the trial's signature and the machine's kind under the runner's lock. The runner's own read (outside the lock,
    before the thread is made) replaces them, as a quick new trial would; the finish must still get the trial's own."""
    seen: list = []
    monkeypatch.setattr(realmodes, "finish", lambda tr, mt, ended, sig, kind, store, overrun: seen.append((sig, kind)) or SimpleNamespace(ok=True))
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    emitted: list[dict] = []
    holder: dict = {}

    def since(mark):  # (after the lock: a new trial starts here, in the window the reads used to be in)
        holder["live"].trial_sig, holder["live"].spec = "NEW", SimpleNamespace(kind="emu")
        return {"overruns": 0, "ticks": 1}

    live = _live(emitted, since=since)
    holder["live"] = live
    reallive.RealLive.hold(cast(Any, live), why="stopped")
    deadline = time.monotonic() + 3.0
    while not seen and time.monotonic() < deadline:
        time.sleep(0.01)
    assert seen == [("sig", "real")], f"the finish got a later trial's signature or kind: {seen}"


def test_a_trial_done_writes_its_level_hold_file(monkeypatch, tmp_path):
    """M12: the level hold's file is saved when the trial is done (its release time, the trim)."""
    monkeypatch.setattr(realmodes, "finish", lambda *a, **k: SimpleNamespace(ok=True))
    monkeypatch.setattr(realmodes.calrecord, "runs_dir", lambda: tmp_path)
    saved: list = []
    ht = SimpleNamespace(release_time=lambda: None, save=lambda path, t, trim: saved.append((path, t, trim)))
    tr = SimpleNamespace(stage="S1", mode="balance", record="r1", t0=0.5)
    realmodes.finish_trial(_live([]), tr, None, "done", "sig", "real", 0.0, ht, "trim", True)
    assert saved == [(tmp_path / "r1.npz", 0.5, "trim")], "the done trial's level hold file was not saved"


def test_a_finish_still_running_at_the_shutdown_is_joined_within_the_bound(monkeypatch):
    monkeypatch.setattr(reallive, "FINISH_JOIN_S", 2.0)
    done = threading.Event()
    t = threading.Thread(target=lambda: (time.sleep(0.3), done.set()), daemon=True)
    t.start()
    live: Any = object.__new__(reallive.RealLive)
    live._finishers = [t]
    reallive.RealLive._join_finishers(live)
    assert done.is_set() and not t.is_alive(), "the shutdown did not wait for the trial's finish"


@pytest.fixture(autouse=True)
def _no_real_store(monkeypatch):
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    monkeypatch.setattr(realmodes, "finish", lambda *a, **k: SimpleNamespace(ok=True))
