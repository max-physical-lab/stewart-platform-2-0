"""A Balance's start (host/served/realmodes.py `start`) on a stub hub: its way home planned in the certify worker, nothing installed when a check
under the install's lock refuses, and (#550) the trial's camera: opened while the way home is certified, waited for before the install, released
when the start fails and kept by the trial it installs."""

from __future__ import annotations

from hwc.serve.control.work import Work
from itertools import chain, repeat
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from core.rig import rig_of
from tests.poses import HOME
from host.safety import certify
from host.served import jobs, realhold, realmodes, realmove, realpark, realscripts
from hwc.serve.machine import idlepark as shared
from host.served.realsensor import RealSensor
from host.served.realtwin import twin_of
from host.session.homeplan import home_plan
from hwc.serve.machine.modes import Hold
from tests.certify_support import CTX, TWIN_RIG, balance_live
from tests.test_real_stop_epoch import plan_stub


def test_a_balance_way_home_is_planned_in_the_worker_and_said_as_balance(monkeypatch):
    frames: list = []
    live, worker = balance_live(monkeypatch, frames)
    s = live.session
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert [c[0] for c in worker.calls] == ["plan_home"], "the way home is the worker's"
    assert worker.calls[0][1][3] is TWIN_RIG, "planned and judged on the twin's rig (its args: start, home, rate, rig)"
    assert worker.calls[0][1][1] is CTX.base, (
        "the way home ends where the Balance works: home made level, on the certified cone"
    )
    assert {f["kind"] for f in frames} == {"balance"} and {f["mode"] for f in frames} == {"balance"}
    assert live.planning is None and s.host.mode.label == "balance"


def test_a_move_a_balance_replaces_keeps_that_as_its_reason(monkeypatch):
    """A Go whose time is up is the host's until its plate has settled: a trial may be installed over it."""
    live, _ = balance_live(monkeypatch, [])
    s, go = live.session, realmove.Go(plan_stub())
    s.host.mode = go
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.session.host.mode.label == "balance" and go.cut == "a balance trial took its place"


def _over_a_move(monkeypatch, tmp_path):
    """(a stub hub whose host still has a Move's Go, its job's id, `start`): the Balance start that finds it."""
    live, _ = balance_live(monkeypatch, [])
    live.jobs, go = jobs.Journal(tmp_path / "jobs.jsonl"), realmove.Go(plan_stub())
    job = live.jobs.intent(go, {"page": "page", "role": "agent"}, [0.0] * 6, "d", False)
    live.jobs.placed(go, live.session)
    live.session.host.mode = go
    return live, go, job


def _refuse(why: str):
    def refuse(*a, **k):
        raise ValueError(why)

    return refuse


@pytest.mark.parametrize(
    "last, why",
    [
        ("the install's look", "not on"),
        ("the drive gate", "doubted"),
        ("a target", "this mode has no target"),
    ],
)
def test_a_balance_refused_at_its_last_checks_leaves_the_move_running_with_no_reason(monkeypatch, tmp_path, last, why):
    """What a trial that never took the machine would have replaced is not what ended the Move: its Go goes on and its journal says so."""
    live, go, job = _over_a_move(monkeypatch, tmp_path)
    msg = {"type": "mode", "mode": "balance"}
    if last == "the install's look":
        live.session.require_on = lambda *a, settle=False, **k: None if settle else _refuse("not on")()
    elif last == "the drive gate":
        monkeypatch.setattr(
            realmodes.zerogate, "drive_gate", lambda live, installing=False, **k: "doubted" if installing else None
        )
    else:
        p = realmodes.Request("balance", 20.0, 1.0, None, "home", at=(1.0, 2.0))
        monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
        monkeypatch.setattr(realmodes, "check_reach", lambda *a: None)  # (the stub plant has no plate)
    with pytest.raises(ValueError, match=why):
        realmodes.start(live, "page", msg)
    realhold.ended_unjudged(live)
    assert live.session.host.mode is go and go.cut is None and live.jobs.record(job)["status"] == "running"


def test_a_balance_that_fails_as_it_goes_in_leaves_no_move_running_in_the_journal(monkeypatch, tmp_path):
    live, go, job = _over_a_move(monkeypatch, tmp_path)
    monkeypatch.setattr("host.session.automodes.rebase", _refuse("no next tick"))
    with pytest.raises(ValueError, match="no next tick"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert isinstance(live.session.host.mode, Hold), "a Balance with no trial drove on"
    realhold.ended_unjudged(live)
    record = live.jobs.record(job)
    assert record["status"] == "ended" and record["evidence"][-1]["why"] == "a balance trial took its place"


def test_a_balance_is_not_installed_when_the_drives_were_taken_in_only_after_the_way_was_planned(monkeypatch):
    """#863: the check before the plan (settle) passed, but under the install's lock the host has not taken the drives in (a tick would drop the
    Balance with a Hold): refused, nothing installed, no trial started."""
    live, worker = balance_live(monkeypatch, [])
    s = live.session
    calls: list[bool] = []

    def require_on(*a, settle=False, **k):
        calls.append(settle)  # (True: the early call, which may wait; False: the call under the install's lock)
        if not settle:
            raise ValueError("the drives just came on and the host has not taken that in yet")

    s.require_on = require_on
    monkeypatch.setattr(realmodes, "begin_trial", lambda *a: pytest.fail("a trial must not start"))
    with pytest.raises(ValueError, match="has not taken that in yet"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert calls == [True, False] and isinstance(s.host.mode, Hold)


def test_a_calibration_file_that_cannot_be_read_is_refused_before_the_balance_is_installed(monkeypatch):
    """#867: the log line's level_why was read after the install: a file that broke in between made the command fail with the Balance driving."""
    import host.session.modectx as modectx

    live, worker = balance_live(monkeypatch, [])
    s = live.session

    def broken():
        raise ValueError("the calibration cannot be read")

    monkeypatch.setattr(modectx, "level_why", broken)
    monkeypatch.setattr(realmodes, "begin_trial", lambda *a: pytest.fail("a trial must not start"))
    with pytest.raises(ValueError, match="cannot be read"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert isinstance(s.host.mode, Hold) and live.planning is None


def test_the_balance_is_logged_with_the_level_why_read_before_it_was_installed(monkeypatch):
    import host.session.modectx as modectx

    live, worker = balance_live(monkeypatch, [])
    s = live.session
    seen: list = []
    s.log = SimpleNamespace(add=lambda *a, **k: seen.append((a, k)))
    monkeypatch.setattr(modectx, "level_why", lambda: "no base level")
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert [k["level_why"] for a, k in seen if a[0] == "mode"] == ["no base level"]


class _Source:
    """camd's side of a held camera (host/served/realsensor.py Holdable): `why` is the subscription's refusal, None a frame flowing; `error` is
    why an open one broke."""

    def __init__(self, events: list[str], why: str | None):
        self.events, self.open_error, self.phase = events, why, "idle"
        self.error: str | None = None

    def acquire(self):
        self.events.append("hold")
        self.phase = "live" if self.open_error is None else "opening"

    def release(self):
        self.events.append("release")
        self.phase, self.error = "idle", None


class _Camera(RealSensor):
    """The real sensor over that source, so a trial meets RealSensor's own interface (#1152): what it was asked, in order."""

    def __init__(self, why: str | None = None):
        self.events: list[str] = []
        super().__init__(_Source(self.events, why), cast(Any, None), lambda: 0.0)

    def wait_ready(self, timeout: float = 1.0):
        self.events.append("ready?")
        return super().wait_ready(timeout)


def _with_camera(monkeypatch, why: str | None = None):
    live, worker = balance_live(monkeypatch, [])
    cam = _Camera(why)
    s = live.session
    s.runner.sensor = cam
    plan = s.way_home
    s.way_home = lambda f=None: (cam.events.append("way home"), plan(f))[1]
    return live, cam


def test_a_trials_camera_is_opened_before_its_way_home_is_certified_and_waited_for_after(monkeypatch):
    """#550: camd's camera is open only for a ball run: its subscription starts at once (camd takes seconds to reopen it at the ball rate), while the
    way home is certified, and the trial waits for its first frame before it installs. The trial keeps the hold: its end releases it."""
    live, cam = _with_camera(monkeypatch)
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert cam.events == ["hold", "way home", "ready?"]
    assert live.trials.camera is not None, "the trial holds the camera until its end"


def test_a_camera_that_does_not_open_refuses_the_trial_and_lets_go(monkeypatch):
    live, cam = _with_camera(monkeypatch, why="camd refused the subscription: recording")
    monkeypatch.setattr(realmodes, "begin_trial", lambda *a: pytest.fail("a trial must not start"))
    with pytest.raises(ValueError, match="camera: camd refused the subscription: recording: the trial is not run"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert cam.events[-1] == "release" and live.trials.camera is None and isinstance(live.session.host.mode, Hold)


def test_a_camera_lost_while_the_way_home_is_certified_refuses_the_trial_and_the_next_one_runs(monkeypatch):
    """#1970: a camera that broke is this start's to refuse, with its reason, and no later one's."""
    live, cam = _with_camera(monkeypatch)
    plan = live.session.way_home

    def lost(f=None):
        cam.sensor.error = "no line from camd for 0.5 s"
        return plan(f)

    live.session.way_home = lost
    with pytest.raises(ValueError, match="camera: no line from camd for 0.5 s: the trial is not run$"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert cam.events[-1] == "release" and live.trials.camera is None and isinstance(live.session.host.mode, Hold)
    assert live.trials.trial is None and cam.state == "idle"

    live.session.way_home = plan
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.trials.trial is not None and live.trials.camera is not None


def test_a_dark_picture_refuses_the_trial_unless_the_ball_is_seen_in_it(monkeypatch):
    live, cam = _with_camera(monkeypatch)
    cam.newest = cast(Any, SimpleNamespace(px=np.zeros(2), det={"lum": 29.0}))
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.trials.trial is not None

    live, cam = _with_camera(monkeypatch)
    dark, seen = SimpleNamespace(px=None, det={"lum": 29.0}), SimpleNamespace(px=np.zeros(2), det={"lum": 29.0})
    pictures = chain([dark, dark], repeat(seen))  # (the first ones miss the ball)
    with monkeypatch.context() as m:
        m.setattr(_Camera, "newest", property(lambda _: next(pictures)), raising=False)
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.trials.trial is not None

    live, cam = _with_camera(monkeypatch)
    cam.newest = cast(Any, SimpleNamespace(px=None, det={"lum": 5.0}))  # (the newest frame the tick took in)
    monkeypatch.setattr(realmodes, "begin_trial", lambda *a: pytest.fail("a trial must not start"))
    with pytest.raises(ValueError, match="the camera's picture is dark"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert cam.events[-1] == "release" and live.trials.camera is None and isinstance(live.session.host.mode, Hold)


def test_a_trial_that_fails_to_install_lets_the_camera_go(monkeypatch):
    live, cam = _with_camera(monkeypatch)
    monkeypatch.setattr("host.session.automodes.rebase", _refuse("no next tick"))
    with pytest.raises(ValueError, match="no next tick"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert cam.events.count("release") == 1 and live.trials.camera is None


def test_a_start_that_fails_once_its_trial_runs_leaves_the_trial_its_camera(monkeypatch):
    """The command is refused and the trial it installed balances on: without its camera it would do so blind, with no loss to end it."""
    live, cam = _with_camera(monkeypatch)
    live.session.log.add = _refuse("the disk is full")
    with pytest.raises(ValueError, match="the disk is full"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.session.host.mode.label == "balance" and live.trials.camera is not None and "release" not in cam.events


def test_a_session_without_a_camera_holds_none(monkeypatch):
    live, worker = balance_live(monkeypatch, [])
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.trials.camera is None


@pytest.fixture(scope="module")
def twin():
    _, safety = twin_of("golf")
    yield safety, rig_of()
    safety.close()


def test_every_start_plans_the_same_fixed_way_from_the_same_pose(monkeypatch, twin):
    """Balance, a script, `move --target home` (no speed), `park` (no speed) and the idle park ask
    the certify worker for the same way from the same pose: no speed of their own (the fixed way,
    host/session/homeplan.py), so the ways to home share one T and the ways to park share one."""
    safety, rig = twin
    live, worker = balance_live(monkeypatch, [])
    s = live.session
    home = np.asarray(HOME, float)
    pose = home + [0, 0, 50, 0, 0, 0]
    s.host.setpoint = pose.copy()
    s.runner.rate = 800.0

    def way_home(plan=None, start=None):
        st = pose.copy() if start is None else np.asarray(start, float)
        return plan(st, home, 800.0) if plan is not None else plan_stub()

    s.way_home = way_home

    def last_way():
        name, args = worker.calls[-1]
        assert name == "plan_home"
        return args[0], args[1], args[4] if len(args) > 4 else None

    judged = pose + [
        0,
        0,
        7,
        0,
        0,
        0,
    ]  # (where a routine was judged from; its way starts there, whatever the setpoint does meanwhile)
    ways = {}
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    ways["balance"] = last_way()
    watch = certify.Watch(
        Work(cast(Any, SimpleNamespace(epoch=0))), {"kind": "script", "name": "routine", "mode": "script"}
    )
    live.planning = watch
    try:
        realscripts.way_home(s, SimpleNamespace(home=home, rig=TWIN_RIG, signature="sig"), judged.copy(), watch)
    finally:
        live.planning = None
    ways["script"] = last_way()
    realmove.start(live, "page", {"target": home.tolist(), "dry": True})
    ways["move"] = last_way()
    realpark.start(live, "page", {"dry": True})
    ways["park"] = last_way()
    shared.park(live, None, {"type": "park", "dry": True})
    ways["idle"] = last_way()

    planned = {}
    for name, (start, target, speed) in ways.items():
        assert speed is None, (name, speed)  # no start carries a speed of its own
        assert np.allclose(start, judged if name == "script" else pose), (name, start)
        planned[name] = home_plan(safety, rig, 800.0, pose, np.asarray(target, float)).T
    assert planned["balance"] == planned["script"] == planned["move"]
    assert planned["park"] == planned["idle"]
