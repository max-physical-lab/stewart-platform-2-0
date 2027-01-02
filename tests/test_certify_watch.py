"""The certifications a command waits for are said in the frames (`certifying`, host/safety/certify.py Watch): Balance's way home (balance) and a Go, each
one worker call at a time (a routine's Run certifies nothing: it was compiled, host/routines/compiled.py). Percent never goes back within
one call; the way home of a Balance is planned in the certify worker, not on the command thread. The worker is a fake here (its process
is tests/test_real_move.py's business): its calls run on a thread, after the Watch is attached, and report what the real walk reports."""

from __future__ import annotations

from kin.crank import ZERO
from hwc.serve.control.work import STOP_CAME
from hwc.serve.control.work import Work
import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from tests.livestub import double_live, live_stub, session_stub
from hwc.serve.refused import HOLD_ENDED, Refused
from host.safety import certify
from host.served import realmodes, realscripts, routinerun
from tests.certify_support import CTX, Call, FakeWorker, live_of, work_of
from tests.helpers import routine_cmd
from host.served.realmodes import Request
from host.session.modegate import Snapshot


def _loaded() -> routinerun.Loaded:
    return routinerun.resolve(routine_cmd(params={"secs": 1.5, "taper": 0.5}))


def _rec():
    return SimpleNamespace(meta={}, attach=lambda *a: None, detach=lambda: None)


def _watch(about: dict, worker: Any = None) -> certify.Watch:
    return certify.Watch(Work(cast(Any, SimpleNamespace(epoch=0))), about, worker)


def _under_way(watch: certify.Watch) -> Any:
    """`watch` is a session's start under way: only then does the end of its work reach its call."""
    return certify.certifying(cast(Any, SimpleNamespace(planning=None)), watch)


def test_within_one_call_the_percent_never_goes_back():
    w = _watch({"kind": "move", "name": "move"}, FakeWorker({}))
    w.attach(cast(Any, Call()))
    w.progress("certifying the way", 0.6)
    w.progress("timing the move", 0.0)
    assert w.state()["percent"] == 60 and w.state()["stage"] == "timing the move"
    gen = w.begin()
    w.attach(cast(Any, Call()))
    assert "percent" not in w.state(), "a new call has reported nothing yet"
    w.progress("checking", 0.1, gen)
    assert w.state()["percent"] == 60, "the percent is the start's: a new call does not take it back"


def test_an_unmeasured_stage_shows_its_name_and_no_percent():
    w = _watch({"kind": "move", "name": "move"}, FakeWorker({}))
    w.begin()
    w.attach(cast(Any, Call()))
    w.progress("certifying the way", 1.0)
    w.progress("timing the move", None)
    assert w.state() == {"kind": "move", "name": "move", "stage": "timing the move", "percent": 99}, (
        "the percent reached so far stays"
    )


def test_a_word_from_the_call_before_does_not_move_the_new_call(monkeypatch):
    """A call's progress is told with its generation: after `begin` the earlier call's late words are not shown."""
    w = _watch({"kind": "move", "name": "move"}, FakeWorker({}))
    old = w.begin()
    w.attach(cast(Any, Call()))
    w.progress("certifying the way", 0.6, old)
    new = w.begin()
    w.attach(cast(Any, Call()))
    w.progress("checking", 0.1, old)  # late, from the call before
    assert "percent" not in w.state() and "stage" not in w.state()
    w.progress("checking", 0.2, new)
    assert w.state()["percent"] == 60, "the start's percent: the new call's 20 % does not take 60 back"


def test_a_stop_during_an_attached_call_cancels_that_call():
    fw = FakeWorker({})
    w = _watch({"kind": "move", "name": "move"}, fw)
    f = Call()
    f.id = 3
    w.begin()
    w.attach(cast(Any, f))
    assert fw.cancelled == [], "nothing is cancelled before a Stop"
    with _under_way(w):
        w.work.end(STOP_CAME)
    assert fw.cancelled == [3], "the in-flight call is cancelled by the Stop"


def test_a_stop_before_the_call_attaches_cancels_it_on_attach():
    fw = FakeWorker({})
    w = _watch({"kind": "move", "name": "move"}, fw)
    w.begin()
    f = Call()
    f.id = 5
    with _under_way(w):
        w.work.end(STOP_CAME)
        assert fw.cancelled == []
        w.attach(cast(Any, f))
    assert fw.cancelled == [5], "a call that attaches after a Stop is cancelled at once"


def test_work_is_refused_for_what_ended_it_first_and_for_a_stop_whenever_one_came():
    """#1981: a start that its bench hold's end had voided was refused as superseded by the next holder's `mode idle`, and pinned the idle park."""
    stops: Any = SimpleNamespace(epoch=4)
    work = Work(stops)
    work.check()
    work.end("the hold on the bench was let go", HOLD_ENDED)
    work.end("superseded by mode idle")
    with pytest.raises(Refused, match="^park: not run: the hold on the bench was let go$") as e:
        work.check("park: ")
    assert e.value.code == HOLD_ENDED
    stops.epoch = 5
    with pytest.raises(Refused, match="not run: a Stop came") as e:
        work.check()
    assert e.value.code is None


def test_a_start_that_ends_leaves_the_watch_of_one_that_began_meanwhile():
    """The idle park's Go is certified on a thread of its own. When it ends, a Stop must still find the start that a person made beside it."""
    live = cast(Any, SimpleNamespace(planning=None))
    parks, persons = _watch({"kind": "move", "name": "park"}), _watch({"kind": "move", "name": "move"})
    park = certify.certifying(live, parks)
    park.__enter__()
    with certify.certifying(live, persons):
        park.__exit__(None, None, None)
        assert live.planning is persons
    assert live.planning is None


# ---- a Stop during a certification: the worker call is cancelled, nothing it certified is installed, no half state is left ----


class SlowWorker(FakeWorker):
    """script_check blocks until it is cancelled, then answers as the real walk does when it is stopped (a `bad` at the sample it stopped)."""

    running: int | None = None  # (no child to restart: a timeout's restart sees nothing running)

    def __init__(self):
        super().__init__({})
        self.release: dict[int, threading.Event] = {}

    def call(self, name, *args, progress=None):
        f = Call()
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


def test_a_stop_with_nothing_running_or_certifying_is_refused_as_before(monkeypatch):
    live, _ = live_of(monkeypatch, [], FakeWorker({}))
    with pytest.raises(ValueError, match="no script is running"):
        realscripts.stop(live)


def test_a_stop_command_runs_on_its_own_thread_and_voids_the_drives_certified_before_it(monkeypatch):
    """The stop verbs go around the command thread (it waits on a certification): RealLive.command starts them at once and counts them."""
    from host.served import reallive
    from host.contract.verbtable import VERBS as verbs

    assert verbs.policy_for("real").stop_now == {("power", "stop"), ("stopScript", None)}
    live: Any = double_live(lambda msg: None)  # (a stub: the attributes command reads, the constructor's own)
    started: list = []
    live.policy, live.stops.epoch = verbs.policy_for("real"), 0
    live.stops.lock = threading.Lock()
    live.inbox = SimpleNamespace(put=lambda page, msg: [], full=lambda page, msg: None)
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
    f = Call()
    f.set_exception(err)
    walks = SimpleNamespace(call=lambda name, *a, progress=None: f, cancel=lambda f: None)
    watch = _watch({"kind": "script", "name": "excite"}, walks)
    watch.work.end(STOP_CAME)
    with pytest.raises(ValueError, match="a Stop came"):
        realscripts.ask(walks, "plan_home", 1, 2, 3, {}, watch=watch)


def test_a_call_that_answers_after_the_start_was_cancelled_is_refused_with_the_cancels_words_and_code():
    """The worker may be past its last look at the cancel: its answer is not used."""
    f = Call()
    f.set_result("a way")
    walks = SimpleNamespace(call=lambda name, *a, progress=None: f, cancel=lambda f: None)
    watch = _watch({"kind": "script", "name": "excite"}, walks)
    watch.work.end("the hold on the bench ran out", HOLD_ENDED)
    with pytest.raises(Refused, match="^plan_home: not run: the hold on the bench ran out$") as e:
        realscripts.ask(walks, "plan_home", 1, 2, 3, {}, watch=watch)
    assert e.value.code == HOLD_ENDED


def test_a_call_that_fails_on_its_own_without_a_stop_says_its_own_failure():
    f = Call()
    f.set_exception(ValueError("leaves the motion space"))
    walks = SimpleNamespace(call=lambda name, *a, progress=None: f, cancel=lambda f: None)
    watch = _watch({"kind": "script", "name": "excite"}, walks)
    with pytest.raises(ValueError, match="leaves the motion space"):
        realscripts.ask(walks, "plan_home", 1, 2, 3, {}, watch=watch)


def test_a_balance_way_home_not_certified_in_time_is_refused_and_nothing_is_installed(monkeypatch):
    frames: list = []
    worker = SlowWorker()  # (never answers before it is cancelled)
    live, ref = live_of(monkeypatch, frames, worker)
    worker.work = work_of(frames, ref)
    s = live.session
    s.require_on = lambda *a, **k: None
    p = Request("balance", 20.0, 1.0, None, "home")
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: Snapshot(kind="emu"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live, scale, ctl=None: CTX)
    monkeypatch.setattr(realscripts, "LIMIT", 0.05)
    monkeypatch.setattr(certify, "GRACE", 0.05)
    with pytest.raises(ValueError, match="not certified: .* not run"):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.planning is None and not ref.get("driven")


def test_a_new_call_does_not_take_the_percent_back(monkeypatch):
    """Across calls the Watch keeps its percent: a new call's early words are not a restart at 0."""
    w = _watch({"kind": "move", "name": "move"}, FakeWorker({}))
    gen = w.begin()
    w.attach(cast(Any, Call()))
    w.progress("checking", 0.6, gen)
    gen2 = w.begin((0.6, 1.0))
    w.attach(cast(Any, Call()))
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
    live, _ref = live_of(monkeypatch, frames, worker)
    s = live.session
    s.require_on = lambda *a, **k: None

    def boom():
        raise RuntimeError("ready gate broke")

    s.ready = boom
    p = Request("balance", 20.0, 1.0, None, "home")
    monkeypatch.setattr(realmodes.modegate, "snapshot", lambda live: Snapshot(kind="emu"))
    monkeypatch.setattr(realmodes, "plan", lambda snap, msg: p)
    monkeypatch.setattr(realmodes, "TRIAL_MODES", ("balance",))
    import host.session.modectx as modectx

    monkeypatch.setattr(modectx, "from_real", lambda live, scale, ctl=None: CTX)
    s.runner.lock = threading.Lock()
    with pytest.raises(RuntimeError):
        realmodes.start(live, "page", {"type": "mode", "mode": "balance"})
    assert live.planning is None, "a failed start left a stale planning Watch behind"


def test_a_stop_while_only_a_certification_runs_cancels_it_and_succeeds():
    """Nothing driving, a certification under way: the Stop cancels the Watch and returns (no refusal, no hold to make)."""
    watch = _watch({"kind": "balance", "name": "balance", "mode": "balance"})
    holds: list = []
    live = live_stub(
        planning=watch,
        session=session_stub(host=SimpleNamespace(mode=realscripts.Hold(ZERO))),
        hold=lambda *a, **k: holds.append(a),
    )
    realscripts.stop(live)
    assert watch.work.over, "the certification was not cancelled"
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
        f = Call()
        f.id = w.running = 7
        watch = _watch({"kind": "script"}, w)
        watch.begin()
        with _under_way(watch):
            if stop_first:  # (a Stop before the call is attached: the attach cancels it)
                watch.work.end(STOP_CAME)
                watch.attach(f)
            else:
                watch.attach(f)
                watch.work.end(STOP_CAME)
        assert w.cancelled == [7] and w.restarted.wait(2), stop_first

    w = Running()
    f = Call()
    f.id = w.running = 8
    watch = _watch({"kind": "script"}, w)
    watch.begin()
    watch.attach(f)
    with _under_way(watch):
        watch.work.end(STOP_CAME)
    f.set_result({})  # (stopped at its next sample)
    assert not w.restarted.wait(0.3)


def test_an_e_stop_cancels_what_is_being_certified(monkeypatch):
    """The command thread waits on a start's certification: an Enable after an E-stop must not wait for a walk whose drive is refused anyway."""
    from host.served import realcmd

    said, w = [], _watch({"kind": "script"})
    monkeypatch.setattr(
        realcmd.powerverb, "power", lambda live, msg, *a: said.append((msg["action"], w.work.over is not None))
    )
    live = live_stub(planning=w)
    realcmd.power_verb(live, None, {"type": "power", "action": "motor"})
    assert w.work.over is None
    realcmd.power_verb(live, None, {"type": "power", "action": "stop"})
    assert w.work.over and said == [("motor", False), ("stop", False)]  # (the machine's stop goes out first)
