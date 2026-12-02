"""The certifications a command waits for are said in the frames (`certifying`, host/safety/certify.py Watch): a script start (kind script),
a recorded start (record) and Balance's way home (balance) as well as a Go, each one worker call at a time. Percent never goes back within
one call; the way home of a Balance is planned in the certify worker, not on the command thread. The worker is a fake here (its process
is tests/test_real_move.py's business): its calls run on a thread, after the Watch is attached, and report what the real walk reports."""

from __future__ import annotations

import threading
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.rules.excite import home as stream_home
from host.safety import certify
from host.served import realmodes, realscripts


class _Call(Future):
    """A call's Future, with the id the worker gives it."""

    id: int


class FakeWorker:
    """`call` runs `work(progress, *args)` on a thread (the real worker's calls run after the Watch is attached); `waiting` says nothing."""

    def __init__(self, work: dict, after=None):
        self.work, self.after, self.ids, self.calls, self.cancelled = work, after or (lambda name, f: None), iter(range(1, 10**6)), [], []

    def call(self, name, *args, progress=None):
        f = _Call()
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


def _work(record_frames: list, live_ref: dict):
    """What the worker does, reporting the stages the real walk reports (admission.CHECK_STAGE; home_plan's say): each progress is the Watch's
    state as the frames would show it at that moment."""
    from host.safety.admission import CHECK_STAGE

    def snap(progress, stage, fraction):
        progress(stage, fraction)
        record_frames.append(dict(live_ref["live"].planning.state()))

    def script_check(progress, name, params, home, rate):
        for k in range(5):
            snap(progress, CHECK_STAGE, k / 4)
        return {"bad": None, "peak": 10.0, "cap": 100.0, "k": 1.0, "accel": 0.0}

    def plan_home(progress, start, home, rate, speed=0.5):
        for k in range(3):
            snap(progress, "certifying the way", k / 2)
        snap(progress, "certifying the way", 1.0)
        snap(progress, "timing the move", 0.0)  # a stage that restarts at 0: the percent holds what it reached
        return PLAN

    return {"script_check": script_check, "plan_home": plan_home}


def _live(monkeypatch, frames, worker):
    s = SimpleNamespace(
        require_on=lambda: None, host=SimpleNamespace(mode=None, setpoint=np.zeros(6)),
        ready=lambda: (SimpleNamespace(home=stream_home(), signature="sig"), None),
        runner=SimpleNamespace(lock=threading.Lock(), rate=800.0, next=0.0),
        way_home=lambda plan=None: plan(np.zeros(6), stream_home(), 800.0) if plan else PLAN, log=SimpleNamespace(add=lambda *a, **k: None))
    ref = {}
    live = SimpleNamespace(session=s, completed=0.0, _stop_epoch=0, planning=None, check_stop=lambda e: None,
                           drive=lambda *a, **k: ref.setdefault("driven", []).append(a))
    ref["live"] = live
    monkeypatch.setattr(realscripts.certify, "worker", lambda sig: worker)
    monkeypatch.setattr(realscripts.zerogate, "gate", lambda live: None)
    monkeypatch.setattr(realscripts, "ScriptRun", type("ScriptRun", (), {"__init__": lambda self, *a, **k: None}))
    worker.work = _work(frames, ref)
    return live, ref


def test_a_script_start_is_certified_as_a_script_in_two_calls_with_percent_that_never_goes_back(monkeypatch):
    frames: list = []
    worker = FakeWorker({})
    live, ref = _live(monkeypatch, frames, worker)
    realscripts.start(live, "page", "excite", {"type": "script", "name": "excite"})
    assert [c[0] for c in worker.calls] == ["script_check", "plan_home"]
    assert live.planning is None and ref.get("driven"), "cleared once it is driven"
    assert {f["kind"] for f in frames} == {"script"} and {f["name"] for f in frames} == {"excite"}
    checks = [f for f in frames if f["stage"].startswith("checking")]
    ways = [f for f in frames if f["stage"] in ("certifying the way", "timing the move")]
    assert [f["percent"] for f in checks] == sorted(f["percent"] for f in checks) and checks[-1]["percent"] == 100
    # plan_home's own stages: 0, 50, 100 of "certifying the way", then "timing the move" at 0 holds the 100 it reached
    assert [f["percent"] for f in ways] == [0, 50, 100, 100, 100]
    assert ways[-1]["stage"] == "timing the move"


def test_a_recorded_script_is_certified_as_a_record(monkeypatch):
    frames: list = []
    live, ref = _live(monkeypatch, frames, FakeWorker({}))
    rec = SimpleNamespace(meta={}, attach=lambda *a: None, detach=lambda: None)
    realscripts.start(live, "page", "excite", {"type": "record"}, rec)
    assert {f["kind"] for f in frames} == {"record"}


def test_a_balance_way_home_is_planned_in_the_worker_and_said_as_balance(monkeypatch):
    frames: list = []
    worker = FakeWorker({})
    live, ref = _live(monkeypatch, frames, worker)
    worker.work = _work(frames, ref)
    s = live.session
    s.runner.sensor_fault = None
    s.ready = lambda: (SimpleNamespace(home=stream_home(), signature="sig"), None)
    s.require_on = lambda: None
    s.host.mode = None
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", record=None, secs=20.0), stage="s", tier="t", scale=1.0)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: SimpleNamespace(sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx
    import host.session.automodes as automodes
    monkeypatch.setattr(modectx, "from_real", lambda live, scale: "ctx")
    monkeypatch.setattr(automodes, "build", lambda ctx, mode, way: ("built", way))
    monkeypatch.setattr(automodes, "rebase", lambda mode, t: None)
    live.start_trial = lambda *a, **k: None
    s.runner.lock = threading.Lock()
    s.log = SimpleNamespace(add=lambda *a, **k: None)
    realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert [c[0] for c in worker.calls] == ["plan_home"], "the way home is the worker's"
    assert {f["kind"] for f in frames} == {"balance"} and {f["mode"] for f in frames} == {"balance"}
    assert live.planning is None and s.host.mode is not None and s.host.mode[0] == "built"


def test_within_one_call_the_percent_never_goes_back():
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, FakeWorker({})))
    w.attach(cast(Any, _Call()))
    w.progress("certifying the way", 0.6)
    w.progress("timing the move", 0.0)
    assert w.state()["percent"] == 60 and w.state()["stage"] == "timing the move"
    w.attach(cast(Any, _Call()))
    assert "percent" not in w.state(), "a new call has reported nothing yet"
    w.progress("checking", 0.1)
    assert w.state()["percent"] == 10
