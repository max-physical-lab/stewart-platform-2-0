"""Authority review of batch-1226-start: the orders of a bench hold's end, the idle park, a start and a recalibration (not for landing)."""

import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from hwc.serve.access import ALLOW

from host.rules.planning import Plan
from host.safety import certify
from host.served import idlepark, realball, realcmd, realmove
from host.served.realmove import Go
from host.session import holding, leasing
from host.session.host import Hold
from tests import test_real_stop_epoch as rse
from tests import test_recalibrate as rc
from tests.helpers import routine_cmd
from tests.test_move_save_window import _hub


def _named(live, page, hold):
    request = SimpleNamespace(query={"hold": hold}, app={ALLOW: SimpleNamespace(own=lambda r: False)})
    leasing.on_page(live.lease)(page, request)


def _held(live, hold, expired=False):
    now = holding.clock() - 100 if expired else None
    holding.take(holding.record_path(), hold, "a job", "a window", ttl_s=30 if expired else 1e9, idle_s=1e9, now=now)


def _let_go(live):
    holding.release(holding.record_path(), "job-1")
    leasing.let_go(live.lease, "job-1")


def _pass(live):
    """One turn of RealLive.watchdog: realhold.watch (its last act is the idle park's pass), then leasing.watch_hold."""
    live.idle.watch()
    leasing.watch_hold(live)


def _join(live):
    if live.idle.worker is not None:
        live.idle.worker.join(5)


def _slow_ask(monkeypatch, s=0.2):
    def ask(walks, name, start, target, *a, watch=None, **k):
        time.sleep(s)
        if watch is not None:
            watch.check()
        return Plan(start, target, 1.0, 1.0, None)

    monkeypatch.setattr(realmove, "ask", ask)


def _wound_down_hub(monkeypatch, tmp_path):
    """The bench is held by job-1, seen by the watchdog, and `park --after 0` was taken; its page has left."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path)
    live.session.host.power = "on"
    _slow_ask(monkeypatch)
    _named(live, 1, "job-1")
    _held(live, "job-1")
    _pass(live)
    live.idle.say(0)
    live.lease.leave(1)
    _pass(live)
    assert live.idle.hold_id == "job-1" and live.idle.after == 0 and live.idle.since is None
    return live


def test_a_wind_down_asked_before_the_release_parks_at_once(monkeypatch, tmp_path):
    live = _wound_down_hub(monkeypatch, tmp_path)
    _let_go(live)
    for _ in range(3):
        _pass(live)
        _join(live)
    got = live.session.host.mode
    assert isinstance(got, Go) and got.park, f"not parking: {live.idle.view(live.session)} pinned={live.idle.pinned}"


@pytest.mark.parametrize("first", ["the park's thread", "the watchdog"])
def test_after_a_run_out_the_machine_does_not_park_by_itself_whichever_thread_is_first(monkeypatch, tmp_path, first):
    live = _wound_down_hub(monkeypatch, tmp_path)
    go = threading.Event()
    if first == "the watchdog":
        real = live.end.guarded
        monkeypatch.setattr(live.end, "guarded", lambda fn, name: real(lambda: (go.wait(5), fn())[1], name))
    _held(live, "job-1", expired=True)
    _pass(live)
    pinned = live.idle.pinned
    go.set()
    _join(live)
    for _ in range(3):
        _pass(live)
        _join(live)
    assert live.idle.pinned == pinned
    assert pinned == leasing.RAN_OUT
    got = live.session.host.mode
    assert not isinstance(got, Go), f"parks by itself after a hold that ran out (#953); T={got.plan.T}"


def test_a_script_whose_hold_ends_before_its_watch_exists_is_not_installed(monkeypatch, tmp_path):
    """realcmd.run frees the readers' camera (up to SWITCH_S = 5 s) and loads the routine between run_refusal and `certifying`."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, said = rse.make_live(monkeypatch, lambda live_: None)
    live.session.host.power = "on"
    held = []
    monkeypatch.setattr(live, "hold", lambda why=None, *a, **k: held.append(why))
    _named(live, 1, "job-1")
    _held(live, "job-1")
    leasing.watch_hold(live)
    assert live.idle.hold_id == "job-1"

    def camera_freed(session):
        _held(live, "job-1", expired=True)
        for _ in range(3):
            leasing.watch_hold(live)

    monkeypatch.setattr(realball, "free_camera", camera_freed)
    msg = routine_cmd()
    leasing.stamp(live, msg, 1)
    why = live.run_command(1, msg)
    assert held and live.idle.pinned == leasing.RAN_OUT
    assert live.session.host.mode is None, f"installed under nobody's hold: {live.session.host.mode.label} (refusal: {why})"


def test_the_dead_jobs_start_is_ended_when_the_next_holder_leads(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    seen = {}

    def during(live):
        live.lease.leave(1)
        _held(live, "job-1", expired=True)
        _held(live, "job-2")
        _named(live, 2, "job-2")
        live.lease.take(2, {"type": "move"})
        leasing.watch_hold(live)
        seen["stopped"] = live.planning.stopped

    live, told = _hub(monkeypatch, tmp_path, during)
    _named(live, 1, "job-1")
    _held(live, "job-1")
    leasing.watch_hold(live)
    msg = {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5}
    leasing.stamp(live, msg, 1)
    why = live.run_command(1, msg)
    assert isinstance(live.session.host.mode, Hold), "moved"  # (never: the lease)
    assert seen["stopped"], f"the dead job's start was spared as the next holder's; refused only by: {why}"


def test_a_cancel_is_never_seen_without_its_words_and_code():
    got = []

    class Seen(certify.Watch):
        def __setattr__(self, name, value):
            super().__setattr__(name, value)
            if name == "stopped" and value:
                with pytest.raises(ValueError) as e:
                    self.check()
                got.append((str(e.value), getattr(e.value, "code", None)))

    Seen({}).cancel("the hold on the bench was let go", "hold_ended")
    assert got == [("not run: the hold on the bench was let go", "hold_ended")]


def _recal(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    w = rc.World(monkeypatch)
    w.move_ends = lambda go: None  # the move goes on
    w.machine.status = lambda: SimpleNamespace(state=w.state, back=None, fault=None)
    host = w.session.host
    host.mode = Hold(np.zeros(6), "idle")
    monkeypatch.setattr(type(host), "power", property(lambda self: w.state, lambda self, v: None), raising=False)
    holds = []

    def hold(why=None, *a, **k):
        holds.append(why)
        host.mode = Hold(np.zeros(6), "idle")

    w.live.hold = hold
    w.live.stops.epoch = 3
    w.live.idle = idlepark.IdlePark(w.live)
    _named(w.live, rc.PAGE, "job-1")
    _held(w.live, "job-1")
    leasing.watch_hold(w.live)
    return w, holds


def test_a_recalibration_ends_with_the_hold_it_was_started_under(monkeypatch, tmp_path):
    """#1952."""
    w, holds = _recal(monkeypatch, tmp_path)
    w.job.start(rc.PAGE, ("me", "page"), 3)
    rc.until_step(w, "home")
    before = len(w.powers)
    w.move_ends = lambda go: w.arrive_held()
    w.arrive_held = lambda: (setattr(w, "pose", rc.HOME.copy()), setattr(w.session.host, "mode", Hold(np.zeros(6))))
    _held(w.live, "job-1", expired=True)
    leasing.watch_hold(w.live)
    pinned = [w.live.idle.pinned]
    w.live.idle.watch()
    pinned.append(w.live.idle.pinned)
    end = w.end()
    print("after the hold ran out:", w.powers[before:], "moves", len(w.moves), "pins", pinned, end, "last pin", w.live.idle.pinned)
    assert len(w.moves) == 1, (w.powers[before:], len(w.moves), pinned, end, w.live.idle.pinned)


def test_the_run_out_pin_outlives_a_recalibration_that_was_cancelled_with_it(monkeypatch, tmp_path):
    """The fix the issue suggests, alone: the job is cancelled in the pass that sees the end; the pin must stand when it is gone."""
    w, holds = _recal(monkeypatch, tmp_path)
    w.job.start(rc.PAGE, ("me", "page"), 3)
    rc.until_step(w, "home")
    _held(w.live, "job-1", expired=True)
    w.live.recal.cancel("the hold on the bench ran out")
    leasing.watch_hold(w.live)
    w.live.idle.watch()  # (the next pass, 50 ms later or before the job's next look)
    w.end()
    assert w.live.idle.pinned == leasing.RAN_OUT, "the pin was lifted by the job on its way out"


# ---- #1890 ----
def _clocked(live, t=100.0):
    clock = SimpleNamespace(t=t)
    live.lease.clock = lambda: clock.t
    return clock


@pytest.mark.parametrize("after", [None, [], "0", True, float("nan")])
def test_a_park_with_a_false_wait_is_never_a_motion_without_the_lease(monkeypatch, tmp_path, after):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path)
    live.session.host.power = "on"
    _slow_ask(monkeypatch, 0)
    clock = _clocked(live)
    live.lease.take(5, {"type": "claim"})
    clock.t += leasing.LEASE + 0.1
    msg = {"type": "park", "after": after}
    took = live.command(msg, 1)
    print("command ->", took, "holder", live.lease.holder)
    live.run_queued()
    assert not isinstance(live.session.host.mode, Go), "a motion admitted without the lease"
    assert live.lease.holder == 5


def test_the_wait_said_over_a_lapsed_lease_undoes_no_pin_and_moves_nothing_while_somebody_is_there(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path)
    live.session.host.power = "on"
    _slow_ask(monkeypatch, 0)
    clock = _clocked(live)
    zero = {"type": "park", "after": 0.0}
    for pin in (leasing.RAN_OUT, idlepark.STOPPED, "park refused: x", "the last move ended: y"):
        live.idle.pin(pin)
        live.lease.take(5, {"type": "claim"})
        clock.t += leasing.LEASE + 0.1
        assert leasing.leads(live, zero, 1, live.policy)
        live.idle.say(0)
        for _ in range(3):
            live.idle.watch()
        assert live.idle.pinned == pin and live.idle.worker is None
    live.idle.pinned = live.idle.after = live.idle.since = None
    live.lease.take(5, {"type": "claim"})  # a live lease: refused; and said just before it came, nothing starts
    assert not leasing.leads(live, zero, 1, live.policy)
    live.idle.say(0)
    live.idle.watch()
    assert live.idle.worker is None
    clock.t += leasing.LEASE + 0.1
    _held(live, "job-2")  # another's hold on the bench
    assert not leasing.leads(live, zero, 1, live.policy)
    live.idle.watch()
    assert live.idle.worker is None


def test_a_queued_wait_does_not_run_once_the_lapsed_holder_is_back(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path)
    clock = _clocked(live)
    live.lease.take(5, {"type": "claim"})
    clock.t += leasing.LEASE + 0.1
    msg = {"type": "park", "after": 0.0}
    leasing.stamp(live, msg, 1)
    assert live.lease.holder == 5
    live.lease.take(5, {"type": "claim"})
    assert "no longer leads" in leasing.run_refusal(live, msg, 1, live.policy)


def test_a_wait_of_nought_said_to_a_pinned_hold_is_not_the_next_holders(monkeypatch, tmp_path):
    """`park --after 0` to a hold that a Stop pinned; then a person works at the machine (their motion lifts the pin) and their page is hidden."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, _ = _hub(monkeypatch, tmp_path)
    live.session.host.power = "on"
    _slow_ask(monkeypatch, 0)
    clock = _clocked(live)
    live.idle.pin(idlepark.STOPPED)
    live.idle.say(0)
    live.idle.watch()
    live.lease.take(5, {"type": "claim"})  # the person's page
    live.idle.watch()
    host = live.session.host
    rest = host.mode
    host.mode, live.started_by = Go(Plan(host.setpoint, host.setpoint, 1.0, 1.0, None), host.t), 5  # their motion
    live.idle.watch()
    host.mode, live.started_by = rest, None
    live.idle.watch()
    said = live.idle.view(live.session)
    clock.t += leasing.LEASE + 0.1  # the page is hidden: its lease lapses
    live.idle.watch()
    assert live.idle.worker is None, f"parks the moment the person's page is hidden, not after {idlepark.PARK_AFTER:.0f} s: {said}"
