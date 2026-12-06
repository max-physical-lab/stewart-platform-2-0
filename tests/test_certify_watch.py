"""The certifications a command waits for are said in the frames (`certifying`, host/safety/certify.py Watch): a script start (kind script),
a recorded start (record) and Balance's way home (balance) as well as a Go, each one worker call at a time. Percent never goes back within
one call; the way home of a Balance is planned in the certify worker, not on the command thread. The worker is a fake here (its process
is tests/test_real_move.py's business): its calls run on a thread, after the Watch is attached, and report what the real walk reports."""

from __future__ import annotations

import threading
from host.base.worker import CallFuture
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.rules.excite import home as stream_home
from tests.livestub import double_live
from host.safety import certify
from host.served import realmodes, realscripts, routinerun
from tests.helpers import routine_cmd


def _loaded() -> routinerun.Loaded:
    return routinerun.resolve(routine_cmd(params={"secs": 1.5, "taper": 0.5}))


def _rec():
    return SimpleNamespace(meta={}, attach=lambda *a: None, detach=lambda: None)


class _Call(CallFuture):
    """A call's Future, with the id the worker gives it (and the worker's quiet wait, `answer`)."""


class FakeWorker:
    """`call` runs `work(progress, *args)` on a thread (the real worker's calls run after the Watch is attached); `waiting` says nothing."""

    running: int | None = None  # (no child: a cancelled call's restart after GRACE sees nothing running)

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
TWIN_RIG = {"twin": "rig"}  # the session twin's rig (identified when calibrated): the way home is planned on it, not on rig JSON


def _work(record_frames: list, live_ref: dict):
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


def _live(monkeypatch, frames, worker):
    s = SimpleNamespace(
        require_on=lambda: None,
        host=SimpleNamespace(mode=None, setpoint=np.zeros(6)),
        ready=lambda: (SimpleNamespace(home=stream_home(), signature="sig", rig=TWIN_RIG), None),
        runner=SimpleNamespace(lock=threading.Lock(), rate=800.0, next=0.0),
        way_home=lambda plan=None: plan(np.zeros(6), stream_home(), 800.0) if plan else PLAN,
        log=SimpleNamespace(add=lambda *a, **k: None),
    )
    ref = {}
    live = SimpleNamespace(
        session=s, admitted_epoch=lambda: 0, planning=None, check_stop=lambda e: None, drive=lambda *a, **k: ref.setdefault("driven", []).append(a)
    )
    ref["live"] = live
    from tests.livestub import stops_for  # lazy: the Stop admission for the stub (RealLive.stops)

    live.stops = stops_for(live)
    monkeypatch.setattr(realscripts.certify, "worker", lambda sig: worker)
    monkeypatch.setattr(realscripts.zerogate, "gate", lambda live: None)
    monkeypatch.setattr(realscripts, "ScriptRun", type("ScriptRun", (), {"__init__": lambda self, *a, **k: None}))
    worker.work = _work(frames, ref)
    return live, ref


def test_a_script_start_is_certified_as_a_script_in_two_calls_with_percent_that_never_goes_back(monkeypatch):
    frames: list = []
    worker = FakeWorker({})
    live, ref = _live(monkeypatch, frames, worker)
    realscripts.start(live, "page", _loaded(), _rec())
    assert [c[0] for c in worker.calls] == ["script_check", "plan_home"]
    assert live.planning is None and ref.get("driven"), "cleared once it is driven"
    assert {f["kind"] for f in frames} == {"record"} and {f["name"] for f in frames} == {_loaded().name}
    checks = [f for f in frames if f["stage"].startswith("checking")]
    ways = [f for f in frames if f["stage"] in ("certifying the way", "timing the move")]
    assert [f["percent"] for f in checks] == sorted(f["percent"] for f in checks) and checks[-1]["percent"] == 90  # its share
    # plan_home's own stages fill its share (90..100 %, a word at most 99): "certifying the way" at 0, 50, 100 %, then "timing the move" is unmeasured: its name, and the percent so far
    assert [f.get("percent") for f in ways] == [90, 95, 99, 99, 99] and ways[-1]["stage"] == "timing the move"


def test_a_recorded_script_is_certified_as_a_record(monkeypatch):
    frames: list = []
    live, ref = _live(monkeypatch, frames, FakeWorker({}))
    rec = SimpleNamespace(meta={}, attach=lambda *a: None, detach=lambda: None)
    realscripts.start(live, "page", _loaded(), rec)
    assert {f["kind"] for f in frames} == {"record"}


def test_a_balance_way_home_is_planned_in_the_worker_and_said_as_balance(monkeypatch):
    frames: list = []
    worker = FakeWorker({})
    live, ref = _live(monkeypatch, frames, worker)
    worker.work = _work(frames, ref)
    s = live.session
    s.runner.sensor_fault = None
    s.ready = lambda: (SimpleNamespace(home=stream_home(), signature="sig", rig=TWIN_RIG), None)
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
    assert worker.calls[0][1][3] is TWIN_RIG, "planned and judged on the twin's rig (its args: start, home, rate, rig)"
    assert {f["kind"] for f in frames} == {"balance"} and {f["mode"] for f in frames} == {"balance"}
    assert live.planning is None and s.host.mode is not None and s.host.mode[0] == "built"


def test_within_one_call_the_percent_never_goes_back():
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, FakeWorker({})))
    w.attach(cast(Any, _Call()))
    w.progress("certifying the way", 0.6)
    w.progress("timing the move", 0.0)
    assert w.state()["percent"] == 60 and w.state()["stage"] == "timing the move"
    gen = w.begin()
    w.attach(cast(Any, _Call()))
    assert "percent" not in w.state(), "a new call has reported nothing yet"
    w.progress("checking", 0.1, gen)
    assert w.state()["percent"] == 60, "the percent is the start's: a new call does not take it back"


def test_an_unmeasured_stage_shows_its_name_and_no_percent():
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, FakeWorker({})))
    w.begin()
    w.attach(cast(Any, _Call()))
    w.progress("certifying the way", 1.0)
    w.progress("timing the move", None)
    assert w.state() == {"kind": "move", "name": "move", "stage": "timing the move", "percent": 99}, "the percent reached so far stays"


def test_a_word_from_the_call_before_does_not_move_the_new_call(monkeypatch):
    """A call's progress is told with its generation: after `begin` the earlier call's late words are not shown."""
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, FakeWorker({})))
    old = w.begin()
    w.attach(cast(Any, _Call()))
    w.progress("certifying the way", 0.6, old)
    new = w.begin()
    w.attach(cast(Any, _Call()))
    w.progress("checking", 0.1, old)  # late, from the call before
    assert "percent" not in w.state() and "stage" not in w.state()
    w.progress("checking", 0.2, new)
    assert w.state()["percent"] == 60, "the start's percent: the new call's 20 % does not take 60 back"


def test_a_stop_during_an_attached_call_cancels_that_call():
    fw = FakeWorker({})
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, fw))
    f = _Call()
    f.id = 3
    w.begin()
    w.attach(cast(Any, f))
    assert fw.cancelled == [], "nothing is cancelled before a Stop"
    w.cancel()
    assert fw.cancelled == [3], "the in-flight call is cancelled by the Stop"


def test_a_stop_before_the_call_attaches_cancels_it_on_attach():
    fw = FakeWorker({})
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, fw))
    w.begin()
    w.cancel()
    assert fw.cancelled == []
    f = _Call()
    f.id = 5
    w.attach(cast(Any, f))
    assert fw.cancelled == [5], "a call that attaches after a Stop is cancelled at once"


# ---- a Stop during a certification: the worker call is cancelled, nothing it certified is installed, no half state is left ----


class SlowWorker(FakeWorker):
    """script_check blocks until it is cancelled, then answers as the real walk does when it is stopped (a `bad` at the sample it stopped)."""

    running: int | None = None  # (no child to restart: a timeout's restart sees nothing running)

    def __init__(self):
        super().__init__({})
        self.release: dict[int, threading.Event] = {}

    def call(self, name, *args, progress=None):
        f = _Call()
        f.id = next(self.ids)
        self.calls.append((name, args))
        gate = self.release[f.id] = threading.Event()

        def run():
            gate.wait(10)
            try:
                f.set_result({"bad": (0.0, [0.0] * 6), "peak": 0.0, "cap": 0.0, "k": 1.0, "accel": 0.0})
            except Exception as e:  # a test's fake: whatever the call ends with, the test sees
                f.set_exception(e)

        threading.Thread(target=run, daemon=True).start()
        return f

    def cancel(self, f):
        super().cancel(f)
        self.release[f.id].set()


def test_a_stop_during_the_check_cancels_the_call_and_leaves_nothing_behind(monkeypatch):
    worker = SlowWorker()
    frames: list = []
    live, ref = _live(monkeypatch, frames, worker)
    worker.work = _work(frames, ref)
    box: dict = {}

    def start():
        try:
            realscripts.start(live, "page", _loaded(), _rec())
        except ValueError as e:
            box["refused"] = str(e)

    t = threading.Thread(target=start)
    t.start()
    for _ in range(500):  # (the start is certifying, its call attached: the Stop cancels it in flight)
        if live.planning is not None and live.planning.future is not None:
            break
        threading.Event().wait(0.01)
    realscripts.stop(live)  # the Stop comes while the check waits: it does not queue behind the start
    t.join(10)
    assert not t.is_alive() and "a Stop came" in box.get("refused", ""), box
    assert worker.cancelled == [1], "the worker's call was cancelled in flight"
    assert live.planning is None and not ref.get("driven") and live.session.host.mode is None, "no half state"
    worker.calls.clear()
    worker.cancelled.clear()
    worker.release.clear()
    live2, ref2 = _live(monkeypatch, [], FakeWorker({}))  # a fresh session: a Run after the Stop works
    live2.planning = None
    realscripts.start(live2, "page", _loaded(), _rec())
    assert ref2.get("driven") and live2.planning is None


def test_a_stop_with_nothing_running_or_certifying_is_refused_as_before(monkeypatch):
    live, _ = _live(monkeypatch, [], FakeWorker({}))
    with pytest.raises(ValueError, match="no script is running"):
        realscripts.stop(live)


def test_a_stop_command_runs_on_its_own_thread_and_voids_the_drives_certified_before_it(monkeypatch):
    """The stop verbs go around the command thread (it waits on a certification): RealLive.command starts them at once and counts them."""
    from host.served import reallive
    from host.contract import verbs

    assert verbs.stop_now_keys() == {("power", "stop"), ("stopScript", None)}
    live: Any = double_live(lambda msg: None)  # (a stub: the attributes command reads, the constructor's own)
    started: list = []
    live.policy, live.stops.epoch = verbs.policy_for("real"), 0
    live.stops.lock = threading.Lock()
    live.inbox = SimpleNamespace(put=lambda page, msg: [])
    live.stops.admitted = {}
    live.stops.queue = SimpleNamespace(submit=lambda key, page, msg: started.append(msg["type"]))
    monkeypatch.setattr(reallive.realcmd, "admit", lambda live, msg, page: True)
    assert live.command({"type": "stopScript"}, 1) is True
    assert started == ["stopScript"] and live.stops.epoch == 1
    assert live.command({"type": "script", "name": "excite"}, 1) is True
    assert started == ["stopScript"] and live.stops.epoch == 1, "a start is queued, not a Stop"


@pytest.mark.parametrize("err", [ValueError("cancelled before it started"), RuntimeError("worker stopped")])
def test_a_call_cancelled_before_it_starts_is_said_as_a_stop(err):
    """The call raises its own words when it was cancelled before it ran: a Stop that came is the refusal, whatever the call raised."""
    f = _Call()
    f.set_exception(err)
    walks = SimpleNamespace(call=lambda name, *a, progress=None: f, cancel=lambda f: None)
    watch = certify.Watch({"kind": "script", "name": "excite"}, cast(Any, walks))
    watch.cancel()
    with pytest.raises(ValueError, match="a Stop came"):
        realscripts.ask(walks, "plan_home", 1, 2, 3, {}, watch=watch)


def test_a_call_that_fails_on_its_own_without_a_stop_says_its_own_failure():
    f = _Call()
    f.set_exception(ValueError("leaves the motion space"))
    walks = SimpleNamespace(call=lambda name, *a, progress=None: f, cancel=lambda f: None)
    watch = certify.Watch({"kind": "script", "name": "excite"}, cast(Any, walks))
    with pytest.raises(ValueError, match="leaves the motion space"):
        realscripts.ask(walks, "plan_home", 1, 2, 3, {}, watch=watch)


def test_a_balance_way_home_not_certified_in_time_is_refused_and_nothing_is_installed(monkeypatch):
    frames: list = []
    worker = SlowWorker()  # (never answers before it is cancelled)
    live, ref = _live(monkeypatch, frames, worker)
    worker.work = _work(frames, ref)
    s = live.session
    s.runner.sensor_fault = None
    s.require_on = lambda: None
    s.host.mode = None
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", record=None, secs=20.0), stage="s", tier="t", scale=1.0)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: SimpleNamespace(sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live, scale: "ctx")
    monkeypatch.setattr(realscripts, "LIMIT", 0.05)
    monkeypatch.setattr(certify, "GRACE", 0.05)
    with pytest.raises(ValueError, match="not certified: .* not run"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.planning is None and s.host.mode is None and not ref.get("driven")


def test_a_two_call_start_has_one_percent_that_never_goes_back_and_reaches_100_only_at_the_finish(monkeypatch):
    """One percent per start (per Watch), not per worker call: script_check fills 0–90 %, plan_home 90–100 % (its share); across the two
    calls the percent is non-decreasing, a word never shows 100 %, and 100 is shown only when the last call has finished."""
    frames: list = []
    live, _ = _live(monkeypatch, frames, FakeWorker({}))
    realscripts.start(live, "page", _loaded(), _rec())
    pcts = [f["percent"] for f in frames if "percent" in f]
    assert pcts == sorted(pcts), pcts
    assert pcts[-1] == 99 and all(p < 100 for p in pcts), pcts  # (100 is the finish: `Watch.finish`, after the last word, not a frame)
    assert max(f["percent"] for f in frames if f["stage"].startswith("checking")) == 90, "script_check ends at its share"
    ways = [f for f in frames if f["stage"] in ("certifying the way", "timing the move")]
    assert [f.get("percent") for f in ways] == [90, 95, 99, 99, 99], "plan_home's words are 90..100 % of the start, never 100"
    assert ways[-1]["stage"] == "timing the move"


def test_a_new_call_does_not_take_the_percent_back(monkeypatch):
    """Across calls the Watch keeps its percent: a new call's early words are not a restart at 0."""
    w = certify.Watch({"kind": "move", "name": "move"}, cast(Any, FakeWorker({})))
    gen = w.begin()
    w.attach(cast(Any, _Call()))
    w.progress("checking", 0.6, gen)
    gen2 = w.begin((0.6, 1.0))
    w.attach(cast(Any, _Call()))
    w.progress("certifying the way", 0.0, gen2)
    assert w.state()["percent"] == 60
    w.progress("certifying the way", 1.0, gen2)
    assert w.state()["percent"] == 99, "a word is never 100: that is the call's finish"
    w.finish(gen2)
    assert w.state()["percent"] == 100


def test_a_balance_start_that_fails_before_its_try_leaves_no_planning_watch(monkeypatch):
    """ready() raising after the Watch is made must not leave it as the session's planning (a stale Watch made Stop report success with
    nothing driving): the Watch lives inside the try whose finally clears it."""
    frames: list = []
    worker = FakeWorker({})
    live, _ref = _live(monkeypatch, frames, worker)
    s = live.session
    s.runner.sensor_fault = None
    s.require_on = lambda: None

    def boom():
        raise RuntimeError("ready gate broke")

    s.ready = boom
    p = SimpleNamespace(request=SimpleNamespace(mode="balance", record=None, secs=20.0), stage="s", tier="t", scale=1.0)
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: SimpleNamespace(sig="sig"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live, scale: "ctx")
    s.runner.lock = threading.Lock()
    with pytest.raises(RuntimeError):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.planning is None, "a failed start left a stale planning Watch behind"


def test_a_stop_while_only_a_certification_runs_cancels_it_and_succeeds():
    """Nothing driving, a certification under way: the Stop cancels the Watch and returns (no refusal, no hold to make)."""
    watch = certify.Watch({"kind": "balance", "name": "balance", "mode": "balance"})
    holds: list = []
    live = SimpleNamespace(
        planning=watch,
        session=SimpleNamespace(host=SimpleNamespace(mode=realscripts.Hold()), runner=SimpleNamespace(lock=threading.RLock())),
        hold=lambda *a, **k: holds.append(a),
    )
    realscripts.stop(live)
    assert watch.stopped, "the certification was not cancelled"
    assert holds == [], "a Stop with nothing driving held nothing"


def test_a_stop_restarts_a_cancelled_call_that_still_runs_after_grace(monkeypatch):
    """#416 review: the wait ends only on the worker's silence, so a walk that keeps talking after its cancel would hold a Stop's start
    open; past GRACE its child is restarted (the call fails, the start is refused). A call that ended in time is left alone."""
    monkeypatch.setattr(certify, "GRACE", 0.05)

    class Running:
        def __init__(self):
            self.running: int | None = None
            self.cancelled: list[int] = []
            self.restarted = threading.Event()

        def cancel(self, f):
            self.cancelled.append(f.id)

        def restart(self):
            self.restarted.set()

    for stop_first in (False, True):
        w = Running()
        f = _Call()
        f.id = w.running = 7
        watch = certify.Watch(about={"kind": "script"}, worker=cast(Any, w))
        watch.begin()
        if stop_first:  # (a Stop before the call is attached: the attach cancels it)
            watch.cancel()
            watch.attach(f)
        else:
            watch.attach(f)
            watch.cancel()
        assert w.cancelled == [7] and w.restarted.wait(2), stop_first

    w = Running()
    f = _Call()
    f.id = w.running = 8
    watch = certify.Watch(about={"kind": "script"}, worker=cast(Any, w))
    watch.begin()
    watch.attach(f)
    watch.cancel()
    f.set_result({})  # (stopped at its next sample)
    assert not w.restarted.wait(0.3)
