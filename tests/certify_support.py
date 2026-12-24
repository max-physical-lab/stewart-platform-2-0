"""The test doubles the Balance start's tests share (tests/test_certify_watch.py, tests/test_balance_start.py): a certify worker whose calls run on a
thread after the Watch is attached, and a stub hub whose Balance start runs through host/served/realmodes.py `start`."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import numpy as np

from host.base.worker import CallFuture
from host.rules.excite import home as stream_home
from host.served import realmodes, realscripts
from host.served.livestate import TrialState
from tests.livestub import LeaseStub, live_stub, session_stub
from host.session.modegate import Snapshot
from host.served.realmodes import Plan, Request

# (the mode context these paths read: host/session/modectx.py)
CTX = SimpleNamespace(level=np.zeros(6), base=stream_home())


class Call(CallFuture):
    """A call's Future, with the id the worker gives it (and the worker's quiet wait, `answer`)."""


class FakeWorker:
    """`call` runs `work(progress, *args)` on a thread (the real worker's calls run after the Watch is attached); `waiting` says nothing."""

    running: int | None = None  # (no child: a cancelled call's restart after GRACE sees nothing running)

    def __init__(self, work: dict, after=None):
        self.work, self.after, self.ids, self.calls, self.cancelled = (
            work,
            after or (lambda name, f: None),
            iter(range(1, 10**6)),
            [],
            [],
        )

    def call(self, name, *args, progress=None):
        f = Call()
        f.id = next(self.ids)
        self.calls.append((name, args))

        def run():
            try:
                f.set_result(self.work[name](progress, *args))
            except Exception as e:  # the fake's failure is the call's, as the worker reports it
                f.set_exception(e)

        threading.Timer(0.05, run).start()  # (attached to its Watch before it runs)
        return f

    def waiting(self, f):
        return None

    def cancel(self, f):
        self.cancelled.append(f.id)


PLAN = SimpleNamespace(T=2.0, Tmin=1.0, binding="speed")
TWIN_RIG = {
    "twin": "rig"
}  # the session twin's rig (identified when calibrated): the way home is planned on it, not on rig JSON


def work_of(record_frames: list, live_ref: dict):
    """What the worker does, reporting the stages the real walk reports (admission.CHECK_STAGE; home_plan's say): each progress is the Watch's
    state as the frames would show it at that moment."""
    from host.safety.admission import CHECK_STAGE

    def snap(progress, stage, fraction):
        progress(stage, fraction)
        record_frames.append(dict(live_ref["live"].planning.state()))

    def script_check(progress, name, params, home, rate, samples=None):
        for k in range(5):
            snap(progress, CHECK_STAGE, k / 4)
        return {"bad": None, "peak": 10.0, "cap": 100.0, "k": 1.0, "accel": 0.0}

    def plan_home(progress, start, home, rate, rig, speed=0.5):
        for k in range(3):
            snap(progress, "certifying the way", k / 2)
        snap(progress, "certifying the way", 1.0)
        progress("timing the move", None)  # not measured: its name only (the frames show no percent through it)
        record_frames.append(dict(live_ref["live"].planning.state()))
        return PLAN

    return {"script_check": script_check, "plan_home": plan_home}


def live_of(monkeypatch, frames, worker):
    s = session_stub(
        require_on=lambda *a, **k: None,
        host=SimpleNamespace(mode=None, setpoint=np.zeros(6)),
        ready=lambda: (SimpleNamespace(home=stream_home(), signature="sig", rig=TWIN_RIG), None),
        way_home=lambda plan=None: plan(np.zeros(6), stream_home(), 800.0) if plan else PLAN,
    )
    ref = {}
    live = live_stub(
        session=s,
        admitted_epoch=lambda: 0,
        planning=None,
        trials=TrialState(),
        drive=lambda *a, **k: ref.setdefault("driven", []).append(a),
    )
    ref["live"] = live
    from tests.livestub import stops_for  # lazy: the Stop admission for the stub (RealLive.stops)

    live.stops = stops_for(live)
    monkeypatch.setattr(realscripts.certify, "planner", lambda sig: worker)
    monkeypatch.setattr(
        realscripts.zerogate, "drive_gate", lambda live, installing=False, action="move", rate_deg_s=None: None
    )
    monkeypatch.setattr(realscripts, "ScriptRun", type("ScriptRun", (), {"__init__": lambda self, *a, **k: None}))
    worker.work = work_of(frames, ref)
    return live, ref


def balance_live(monkeypatch, frames: list):
    """A stub hub whose Balance start runs through realmodes.start with a worker that plans the way home: (live, worker)."""
    worker = FakeWorker({})
    live, ref = live_of(monkeypatch, frames, worker)
    worker.work = work_of(frames, ref)
    s = live.session
    s.runner.sensor_fault = None
    s.ready = lambda: (SimpleNamespace(home=stream_home(), signature="sig", rig=TWIN_RIG), None)
    s.require_on = lambda *a, **k: None
    s.host.mode = None
    p = Plan(Request("balance", 20.0, 1.0, None, "home"), "s", 1.0)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: Snapshot(kind="emu", sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx
    import host.session.automodes as automodes

    monkeypatch.setattr(modectx, "from_real", lambda live, scale, ctl=None: CTX)
    monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: ("built", way))
    monkeypatch.setattr(automodes, "rebase", lambda mode, t: None)
    live.start_trial = lambda *a, **k: None
    live.lease = LeaseStub(holder="page")  # (the page that sent the start)
    s.runner.lock = threading.Lock()
    s.log = SimpleNamespace(add=lambda *a, **k: None)
    return live, worker
