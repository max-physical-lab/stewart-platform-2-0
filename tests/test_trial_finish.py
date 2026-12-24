"""The trial finish (round 7 review): an evidence write that fails is said to the page (never silence), the trial's signature and kind are
read under the runner's lock (a new trial may replace them at once), and a finish
still running at the shutdown is joined within FINISH_JOIN_S."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from control.balltests import START_S, program
from host.safety.trialmeter import Meter, Trial
from host.served import realmodes, reallive, seenball
from host.session.modes import Balance
from tests.livestub import real_live, session_stub
from tests.livestub import LeaseStub


def _live(emitted: list, since=None) -> Any:
    host = SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None)
    runner = SimpleNamespace(
        lock=threading.RLock(), since=since or (lambda mark: {"overruns": 0, "ticks": 1}), mark=lambda: 0
    )
    live: Any = real_live(None, emitted.append)
    live.session = session_stub(host=host, runner=runner, mode="trial")
    live.trials.trial = SimpleNamespace(
        over=lambda t: False, stage="S1", mode="balance", record=None, ctl="", asked=None
    )
    live.trials.meter, live.trials.mark, live.trials.sig = None, 0, "sig"
    live.recs.recording, live.started_by = None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = LeaseStub(holder=None)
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
    tr = SimpleNamespace(stage="S1", mode="balance", record="r9", ctl="", asked="cli-7")
    realmodes.finish_trial(live, tr, None, "stopped", "sig", "real", 0.0)
    errors = [m for m in emitted if m["type"] == "error"]
    assert errors and "No space left on device" in errors[0]["message"], "the page was not told the evidence was lost"
    trials = [m for m in emitted if m["type"] == "trial"]
    assert trials and trials[0]["ok"] is False, "the trial did not end on the page"
    assert trials[0]["id"] == "cli-7"  # (its client's own, told from another trial's: host/client/trials.py run_trial)


def test_the_trial_signature_and_kind_are_read_under_the_lock(monkeypatch):
    """Nit (a): hold() reads the trial's signature and the machine's kind under the runner's lock. The runner's own read (outside the lock,
    before the thread is made) replaces them, as a quick new trial would; the finish must still get the trial's own."""
    seen: list = []
    monkeypatch.setattr(
        realmodes,
        "finish",
        lambda tr, mt, ended, sig, kind, store, overrun: (
            seen.append((sig, kind)) or SimpleNamespace(ok=True, checks=[])
        ),
    )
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


def test_a_finish_still_running_at_the_shutdown_is_joined_within_the_bound(monkeypatch):
    monkeypatch.setattr(realmodes, "FINISH_JOIN_S", 2.0)
    done = threading.Event()
    t = threading.Thread(target=lambda: (time.sleep(0.3), done.set()), daemon=True)
    t.start()
    realmodes.join_finishers([t])
    assert done.is_set() and not t.is_alive(), "the shutdown did not wait for the trial's finish"


def test_the_ball_size_seen_is_there_for_the_next_trial(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert seenball.load("real") is None
    tr = SimpleNamespace(stage="S1", mode="balance", record=None, ctl="", asked=None)
    realmodes.finish_trial(_live([]), tr, None, "stopped", "sig", "real", 0.0, 42.4)
    assert seenball.load("real") == 42.4 and seenball.load("emu") is None  # (the emulator's ball is not the machine's)


@pytest.fixture(autouse=True)
def _no_real_store(monkeypatch):
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    monkeypatch.setattr(realmodes, "finish", lambda *a, **k: SimpleNamespace(ok=True, checks=[]))


def test_the_meter_a_ball_tests_program_starts_with_knows_the_rigs_frame_rate():
    """Without it a failure on too few of the camera's frames would count against the law (#2000)."""
    law: Any = SimpleNamespace(r=None, set_target=print, check_path=print, set_path=print)
    live, mode = _live([]), Balance(law, 0.55, 33.5, camera=None, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    live.session.host.mode = mode
    live.session.ready = lambda: [SimpleNamespace(home=np.zeros(6), rig={"camera": {"fps": 90}})]
    req = realmodes.Request("balance", 10.0, 1.0, None, "home", test=program("G4", 2))
    realmodes.install_trial(live, "page", realmodes.Plan(req, "S2", 1.0), None, "sig")
    assert mode.play is not None
    mode.play.start(12.5)
    assert live.trials.meter.fps == 90.0 and mode.on_sight == live.trials.meter.see


def test_a_ball_tests_verdict_is_the_trials_and_the_tilts_ladder_gets_no_evidence_of_it(monkeypatch):
    monkeypatch.setattr(
        realmodes, "finish", lambda *a, **k: pytest.fail("a ball test wrote evidence for the tilt's ladder")
    )
    p = program("G4", 2)
    tr = Trial("balance", "S2", 1.0, 10.0, START_S, "t", test=p, asked="cli-8").begin(12.5)
    mt = Meter(tr, np.zeros(6), 12.0)
    for t in np.arange(0.0, p.secs, 0.02):
        mt.see(12.5 + t, (125.0 if t > 8.0 else 0.0, 0.0))
    emitted: list[dict] = []
    realmodes.finish_trial(_live(emitted), tr, mt, "done", "sig", "real", 0.0, test=mt.tested("done"))
    (told,) = emitted
    assert (told["type"], told["ended"], told["ok"], told["run"]) == ("trial", "done", False, "t")
    assert told["id"] == "cli-8"
    assert (
        told["test"]["said"].startswith("G4 seed 2: at the rail at 8.02 s, 125 mm out")
        and told["test"]["start_s"] == 2.5
    )
    assert "each" not in told["test"]["steps"] and [c["ok"] for c in told["checks"]] == [False, True, True]
