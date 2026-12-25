"""The trial finish (round 7 review): the machine's kind is the one read under the runner's lock, and a trial that cannot be judged is said to the
page."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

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
    live.trials.meter, live.trials.mark = None, 0
    live.recs.recording, live.started_by = None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = LeaseStub(holder=None)
    return live


def test_an_error_while_the_trial_is_judged_is_said_to_the_page_and_the_trial_still_ends(monkeypatch):
    """It runs on the finish thread, whose guard ends the hub on whatever leaves it."""

    def broken(*a, **k):
        raise KeyError("fps")

    monkeypatch.setattr(realmodes, "verdict", broken)
    emitted: list[dict] = []
    mt: Any = SimpleNamespace(summary=lambda *a: {}, ball=lambda: {"score": None})
    tr = SimpleNamespace(stage="S1", mode="balance", record="r9", ctl="", asked="cli-7")
    realmodes.finish_trial(_live(emitted), tr, mt, "done", "real", 0.0)
    error, told = emitted
    assert error["type"] == "error" and "not judged" in error["message"] and "fps" in error["message"]
    assert (told["type"], told["ok"], told["checks"], told["id"]) == ("trial", False, [], "cli-7")


def test_the_machines_kind_is_read_under_the_lock(monkeypatch):
    """Nit (a): hold() reads the machine's kind under the runner's lock. The runner's own read (outside the lock, before the thread is made)
    replaces it, as a machine that comes up in between would; the finish must still get the trial's own."""
    seen: list = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, kind, *a: seen.append(kind))
    holder: dict = {}

    def since(mark):  # (after the lock)
        holder["live"].spec = SimpleNamespace(kind="emu")
        return {"overruns": 0, "ticks": 1}

    live = _live([], since=since)
    holder["live"] = live
    reallive.RealLive.hold(cast(Any, live), why="stopped")
    deadline = time.monotonic() + 3.0
    while not seen and time.monotonic() < deadline:
        time.sleep(0.01)
    assert seen == ["real"], f"the finish got a later machine's kind: {seen}"


def test_the_ball_size_seen_is_there_for_the_next_trial(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    assert seenball.load("real") is None
    tr = SimpleNamespace(stage="S1", mode="balance", record=None, ctl="", asked=None)
    realmodes.finish_trial(_live([]), tr, None, "stopped", "real", 0.0, 42.4)
    assert seenball.load("real") == 42.4 and seenball.load("emu") is None  # (the emulator's ball is not the machine's)


def test_the_meter_a_ball_tests_program_starts_with_knows_the_rigs_frame_rate():
    """Without it a failure on too few of the camera's frames would count against the law (#2000)."""
    law: Any = SimpleNamespace(r=None, set_target=print, check_path=print, set_path=print)
    live, mode = _live([]), Balance(law, 0.55, 33.5, camera=None, log=False)  # pyright: ignore[reportArgumentType] — no frame here
    live.session.host.mode = mode
    live.session.ready = lambda: [SimpleNamespace(home=np.zeros(6), rig={"camera": {"fps": 90}})]
    req = realmodes.Request("balance", 10.0, 1.0, None, "home", test=program("G4", 2))
    realmodes.install_trial(live, "page", realmodes.Plan(req, "S2", 1.0), None, live.work)
    assert mode.play is not None
    mode.play.start(12.5)
    assert live.trials.meter.fps == 90.0 and mode.on_sight == live.trials.meter.see


def test_a_ball_tests_verdict_is_the_trials():
    p = program("G4", 2)
    tr = Trial("balance", "S2", 1.0, 10.0, START_S, "t", test=p, asked="cli-8").begin(12.5)
    mt = Meter(tr, np.zeros(6), 12.0)
    for t in np.arange(0.0, p.secs, 0.02):
        mt.see(12.5 + t, (125.0 if t > 8.0 else 0.0, 0.0))
    emitted: list[dict] = []
    realmodes.finish_trial(_live(emitted), tr, mt, "done", "real", 0.0, test=mt.tested("done"))
    (told,) = emitted
    assert (told["type"], told["ended"], told["ok"], told["run"]) == ("trial", "done", False, "t")
    assert told["id"] == "cli-8"
    assert (
        told["test"]["said"].startswith("G4 seed 2: at the rail at 8.02 s, 125 mm out")
        and told["test"]["start_s"] == 2.5
    )
    assert "each" not in told["test"]["steps"] and [c["ok"] for c in told["checks"]] == [False, True, True]
