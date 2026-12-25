"""#863: the machine says `on` a tick or more before the host does, and the host's tick that takes it in replaces `host.mode` with a Hold. A motion
installed in that window is gone with `ok` said, so `Session.require_on` (what every drive entry calls) refuses it, or, for a caller outside the
runner's lock, waits for that tick first (`settle`). Measured before: 11 of 56 emulated installs right after `wait("on")` were dropped, each with
`host.power == "enabling"`.

#1833: a start certified from the setpoint (`still`) also waits for a hold's setpoint to stand first, in frames the daemon stamped after it took
that hold: the hold a routine's end or a stop leaves goes on moving it a while, and the start's install refused a setpoint that moved while it
was certified as a machine that moved."""

import threading
from collections import deque
from types import MethodType, SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.cal import zerogate
from host.served import realmodes, realmove, realscripts
from host.served.realsession import ON_SETTLE_S, STOOD_S, Session, stood
from host.base.linkvocab import Status
from host.base.rate import HOST_HZ
from host.base.refused import SETPOINT_MOVED, Refused
from host.rtclient.conn import RtError
from host.safety import certify
from host.session import streamverb
from host.session.host import Hold
from tests.certify_support import balance_live
from tests.livestub import host_stub, live_stub, resting_machine, runner_stub, session_stub


def session(*, host_sees_on_after: float | None):
    """A session whose machine says `on` at once; its host takes that in after `host_sees_on_after` link s of sleeping (None: never)."""
    now = [0.0]
    host = SimpleNamespace(power="enabling", lost=None)

    def sleep(dt: float) -> None:
        now[0] += dt
        if host_sees_on_after is not None and now[0] >= host_sees_on_after:
            host.power = "on"

    s = SimpleNamespace(
        host=host,
        waiting=None,
        clock=SimpleNamespace(now=lambda: now[0], sleep=sleep),
        machine=SimpleNamespace(status=lambda: SimpleNamespace(state="on")),
        wait=lambda state, timeout=20.0: True,
    )
    s.runner = SimpleNamespace(lock=threading.RLock())  # (set after: a stub built with runner= is the ratchet's)
    s.wait_driving = MethodType(Session.wait_driving, s)
    return s, now


def test_a_caller_under_the_lock_is_refused_while_the_host_has_not_taken_the_drives_in():
    s, now = session(host_sees_on_after=0.1)
    with pytest.raises(ValueError, match="host has not taken that in yet"):
        Session.require_on(cast(Any, s))
    assert now[0] == 0.0  # (refused at once: it cannot wait, the tick that would take it in needs the lock it holds)


@pytest.mark.parametrize(("state", "then"), [("enabling", "it is coming on"), ("off", "Enable it first")])
def test_a_machine_that_is_coming_on_is_not_told_to_be_enabled(state, then):
    s, _ = session(host_sees_on_after=0.0)
    s.machine.status = lambda: SimpleNamespace(state=state)
    with pytest.raises(ValueError, match=f"the machine is {state}: {then}"):
        Session.require_on(cast(Any, s), settle=True)


def test_a_caller_outside_the_lock_settles_until_the_host_has_taken_them_in():
    s, now = session(host_sees_on_after=0.3)
    Session.require_on(cast(Any, s), settle=True)
    assert s.host.power == "on" and 0.3 <= now[0] < ON_SETTLE_S


def test_a_host_that_never_takes_them_in_is_refused_after_the_settle_time():
    s, now = session(host_sees_on_after=None)
    with pytest.raises(ValueError, match="host has not taken that in yet"):
        Session.require_on(cast(Any, s), settle=True)
    assert ON_SETTLE_S <= now[0] < ON_SETTLE_S + 0.1


def test_the_tick_that_took_them_in_has_finished_when_the_wait_returns():
    """host.power turns on at the head of the tick, the Hold it installs is written later, under the runner's lock: the wait returns after both."""
    s, _ = session(host_sees_on_after=None)
    holding, done, order = threading.Event(), threading.Event(), []

    def tick() -> None:
        with s.runner.lock:
            s.host.power = "on"
            holding.set()
            done.wait(2.0)
            order.append("hold installed")

    t = threading.Thread(target=tick)
    t.start()
    holding.wait(2.0)
    threading.Timer(0.05, done.set).start()
    assert s.wait_driving(5.0) is True
    order.append("wait returned")
    t.join()
    assert order == ["hold installed", "wait returned"]


def test_a_settled_install_is_never_dropped_on_the_emulator():
    """End to end on the emulated G474: an install made right after the Enable, the way Live.drive makes it, survives (12 Enables; before the fix
    about one in five was replaced by the host's Hold)."""
    from tests.emufix import crude_session, wait_booted

    class Marked(Hold):
        pass

    s = crude_session()
    dropped = []
    try:
        wait_booted(s)
        for i in range(12):
            s.send_power("enable")
            assert s.wait("on", 10.0)
            s.require_on(settle=True)
            with s.runner.lock:
                s.require_on()
                s.host.mode = Marked(s.host.setpoint.copy())
            s.clock.sleep(0.3)
            if not isinstance(s.host.mode, Marked):
                dropped.append(i)
            s.send_power("release")
            s.wait(("off", "fault"), 10.0)
            s.clock.sleep(0.3)
    finally:
        s.close()
    assert dropped == []


FRAME = 0.02  # link s between the daemon's telemetry frames (TELEM_STRIDE 16 ticks at 800 Hz)
CREEP = 1e-4  # mm a frame: the pose filter closing on a routine's end, as measured on the emulator (#1833)


def start_watch() -> certify.Watch:
    return certify.Watch(certify.Work(cast(Any, SimpleNamespace(epoch=0))), {"kind": "move", "name": "move"})


def holding(
    *,
    moves_until: float | None,
    moves_from: float = 0.0,
    axis: int = 0,
    mode: Any = None,
    stood_before: bool = False,
    last_frame: float | None = None,
    answers: bool = True,
):
    """A session on, its host holding (or in `mode`), the daemon told that hold at link s 0 (`answers`: it takes it; else no answer comes). Every
    FRAME link s of sleeping mirrors a telemetry frame into the setpoint history (the last at link s `last_frame`; None: they go on), the setpoint
    creeping CREEP a frame on `axis` between `moves_from` and `moves_until` link s (None: for ever), else standing. The frames from before the hold
    moved too, or `stood_before`."""
    now, n = [0.0], [0]
    host = host_stub(power="on", lost=None, mode=Hold(np.zeros(6), "script") if mode is None else mode, ticks=deque())

    def frame(t: float, moving: bool) -> None:
        if moving:
            host.setpoint = host.setpoint + CREEP * np.eye(6)[axis]
        host.ticks.append((t, host.setpoint.copy()))

    for k in range(5, 0, -1):
        frame(-k * FRAME, not stood_before)

    def sleep(dt: float) -> None:
        now[0] += dt
        while (t := (n[0] + 1) * FRAME) <= now[0] + 1e-9:
            n[0] += 1
            if last_frame is None or t < last_frame + 1e-9:
                frame(t, moves_from - 1e-9 < t and (moves_until is None or t < moves_until - 1e-9))

    def rpc(cmd: str, timeout_s: float) -> str:
        if not answers:
            raise RtError(f"no answer to {cmd} in {timeout_s:g} s")
        return cmd

    clock = SimpleNamespace(now=lambda: now[0], sleep=sleep)
    daemon = resting_machine(tape_dropped=0, client=SimpleNamespace(connected=True, rpc=rpc))
    s = session_stub(
        host=host,
        clock=clock,
        machine=resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on")),
        runner=runner_stub(host=host, clock=clock, machine=daemon),
        waiting=None,
    )
    if isinstance(host.mode, Hold):
        s.runner.forward_mode()
    return s, now


NOT_AT_REST = r"was not seen at rest in the 2 s this start waited for it"


@pytest.mark.parametrize("axis", range(6))
def test_a_start_waits_for_a_holds_setpoint_to_stand_and_takes_it_once_it_has(axis):
    """The creep's last frame is at 0.08: the setpoint is the same in the frames at 0.08, 0.1 and 0.12, three (chosen), no fewer and no more."""
    s, now = holding(moves_until=0.1, axis=axis)
    s.require_on(settle=True, still=start_watch())
    stood = s.host.setpoint.copy()
    assert now[0] == pytest.approx(0.12, abs=0.011)
    assert all(np.array_equal(p, stood) for _, p in list(s.host.ticks)[-3:])
    s.clock.sleep(10 * FRAME)
    assert np.array_equal(s.host.setpoint, stood)


def test_the_frames_from_before_a_hold_do_not_say_that_it_stands():
    """The first Go after a fresh Enable and `mode move`: the frames of the rest before the hold were the same, so the start took a setpoint the
    hold then moved, and its install refused it (5 of 5 on the emulator)."""
    s, now = holding(moves_until=0.1, stood_before=True)
    s.require_on(settle=True, still=start_watch())
    assert now[0] == pytest.approx(0.12, abs=0.011)


@pytest.mark.parametrize("n", [0, 1, 2])
def test_fewer_than_three_frames_since_the_hold_are_not_known_to_stand(n):
    """Telemetry ends `n` frames after the hold (and with no link time in its frames the history is empty: host/served/rtrun.py mirror_host)."""
    s, now = holding(moves_until=0.0, stood_before=True, last_frame=n * FRAME)
    with pytest.raises(Refused, match=NOT_AT_REST):
        s.require_on(settle=True, still=start_watch())
    assert ON_SETTLE_S <= now[0] < ON_SETTLE_S + 0.1


@pytest.mark.parametrize("ago", [(0.0402, 0.0201, 0.0), (0.06, 0.0)], ids=["frames a little late", "frames lost"])
def test_a_setpoint_that_moved_in_the_last_40_ms_does_not_stand_however_far_apart_its_ticks_are(ago):
    """The tape has a hole there and the telemetry's frames are all there is: the one in force when the 40 ms began had another setpoint."""
    moved = deque((1.0 - t, np.array([float(t == ago[0]), 0, 30, 0, 0, 0])) for t in ago)
    host = host_stub(setpoint=moved[-1][1], ticks=moved)
    assert not stood(host, 0.9, 1.0)
    host.ticks = deque((t, host.setpoint) for t, _ in moved)
    assert stood(host, 0.9, 1.0)


def test_a_setpoint_that_moved_and_came_back_within_the_40_ms_does_not_stand():
    """The one in force as that time began and the newest agree: a tick between them tells that it moved."""
    there, away = np.zeros(6), np.full(6, 1.0)
    assert not stood(host_stub(setpoint=there, ticks=deque([(0.955, there), (0.98, away), (1.0, there)])), 0.9, 1.0)
    assert stood(host_stub(setpoint=there, ticks=deque([(0.955, there), (0.98, there), (1.0, there)])), 0.9, 1.0)


def test_a_setpoint_that_stood_when_telemetry_ended_does_not_stand_for_ever():
    s, now = holding(moves_until=0.0, last_frame=1.0)
    s.clock.sleep(1.0)
    s.require_on(settle=True, still=start_watch())
    assert now[0] == 1.0
    s.clock.sleep(0.2)  # (past what the history keeps: control/estimator.py HISTORY)
    with pytest.raises(Refused, match=NOT_AT_REST):
        s.require_on(settle=True, still=start_watch())


def test_a_setpoint_heard_of_again_after_a_hole_is_not_known_to_have_stood_through_it():
    """No tick for 50 ms while the hold still moved: the first one after says where the setpoint is, not since when."""
    tick = 1 / HOST_HZ
    hole = [(k * tick, np.full(6, k * CREEP)) for k in (1, 2)]
    now = 2 * tick + 0.05
    host = host_stub(setpoint=np.full(6, 1.0), ticks=deque([*hole, (now, np.full(6, 1.0))]))
    assert not stood(host, 0.0, now)
    while now < 2 * tick + 0.05 + STOOD_S - 1.5 * tick:
        now += tick
        host.ticks.append((now, np.full(6, 1.0)))
        assert not stood(host, 0.0, now)
    host.ticks.append((now + tick, np.full(6, 1.0)))
    assert stood(host, 0.0, now + tick)


def test_a_hold_the_daemon_has_not_taken_is_not_known_to_stand():
    s, _ = holding(moves_until=0.0, stood_before=True, answers=False)
    with pytest.raises(Refused, match=NOT_AT_REST):
        s.require_on(settle=True, still=start_watch())


@pytest.mark.parametrize("told", [False, True], ids=["not told of it", "has not answered"])
def test_a_hold_that_follows_another_does_not_stand_by_the_time_that_one_was_taken_at(told):
    """The setpoint stood in the last hold. Until the daemon has taken the next one, nothing says where that one leaves it."""
    s, now = holding(moves_until=0.0)
    s.clock.sleep(STOOD_S + FRAME)
    s.require_on(settle=True, still=start_watch())
    s.host.mode = Hold(s.host.setpoint.copy(), "stopped")

    def start_meanwhile(*_: Any, **__: Any) -> None:
        with pytest.raises(Refused, match=NOT_AT_REST):
            s.require_on(settle=True, still=start_watch())

    if told:
        s.runner.machine.client.rpc = start_meanwhile
        s.runner.forward_mode()
    else:
        start_meanwhile()
        s.runner.forward_mode()
    taken = now[0]
    assert taken >= ON_SETTLE_S
    s.require_on(settle=True, still=start_watch())
    assert now[0] == pytest.approx(taken + STOOD_S + FRAME, abs=0.011 + FRAME)


def test_a_hold_whose_setpoint_never_stands_is_refused_after_the_settle_time():
    s, now = holding(moves_until=None)
    with pytest.raises(Refused, match=NOT_AT_REST) as e:
        s.require_on(settle=True, still=start_watch())
    assert e.value.code == SETPOINT_MOVED  # (what a recorder asks again on: host/analysis/recdrive.py)
    assert ON_SETTLE_S <= now[0] < ON_SETTLE_S + 0.1


@pytest.mark.parametrize("what, why", [("off", "Enable it first"), ("lost", "pose is unknown")])
def test_a_machine_that_cannot_drive_is_refused_at_once_whatever_its_setpoint_does(what, why):
    s, now = holding(moves_until=None)
    if what == "off":
        s.machine.status = lambda: Status(np.zeros(6), np.zeros(6), state="off")
    else:
        s.host.lost = "the crank angles have no platform pose"
    with pytest.raises(ValueError, match=why):
        s.require_on(settle=True, still=start_watch())
    assert now[0] == 0.0


def test_the_wait_for_the_setpoint_comes_after_the_wait_for_the_drives():
    """What the setpoint did before the host took the drives in says nothing of the hold they come on in."""
    s, now = holding(moves_from=0.3, moves_until=0.4)
    s.host.power = "enabling"
    sleep = s.clock.sleep

    def sleep_until_on(dt: float) -> None:
        sleep(dt)
        if now[0] >= 0.3:
            s.host.power = "on"

    s.clock.sleep = sleep_until_on
    s.require_on(settle=True, still=start_watch())
    assert now[0] == pytest.approx(0.42, abs=0.011)


def test_a_resting_hold_a_mode_that_drives_and_a_caller_that_does_not_start_are_not_waited_for():
    """A mode that drives is the start's own checks' to refuse ("still moving"); a hold of its own (`mode idle`) is installed on a moving
    setpoint as it is."""
    resting, now = holding(moves_until=0.0)
    resting.clock.sleep(STOOD_S + FRAME)
    at = now[0]
    resting.require_on(settle=True, still=start_watch())
    assert now[0] == at
    driving, now = holding(moves_until=None, mode=SimpleNamespace(label="move"))
    driving.require_on(settle=True, still=start_watch())
    assert now[0] == 0.0
    hold, now = holding(moves_until=None)
    hold.require_on(settle=True)
    assert now[0] == 0.0


def start_over(monkeypatch, verb, s):
    """(the hub over the session `s`, `verb`'s start on it): a start that gets past its wait for the setpoint fails the test."""
    s.ready = lambda: pytest.fail("the start went on from a setpoint that still moved")
    live = live_stub(session=s, wall=SimpleNamespace(mode=None))
    if verb == "balance":  # (its plan and its readiness come before the machine is asked)
        live, _ = balance_live(monkeypatch, [])
        live.session.require_on = s.require_on
    monkeypatch.setattr(zerogate, "drive_gate", lambda *a, **k: None)
    go = {"type": "move", "target": [0.0] * 6, "speed": 0.5}
    routine = cast(Any, SimpleNamespace(script=lambda: SimpleNamespace(label="Routine x")))
    return live, {
        "move": lambda: realmove.start(live, 1, go),
        "script": lambda: realscripts.start(live, 1, routine, None),
        "balance": lambda: realmodes.start(live, 1, {"type": "mode", "mode": "balance"}),
        "stream": lambda: streamverb.stream(live, 1, {"type": "stream", "target": [0.0] * 6}),
    }[verb]


@pytest.mark.parametrize("verb", ["move", "script", "balance", "stream"])
def test_every_start_certified_from_the_setpoint_waits_for_it_to_stand(monkeypatch, verb):
    """Each of the four starts asks for a setpoint that stands: over a hold that never does, it is refused in those words and goes no further."""
    s, now = holding(moves_until=None)
    live, start = start_over(monkeypatch, verb, s)
    with pytest.raises(Refused, match=NOT_AT_REST):
        start()
    assert now[0] >= ON_SETTLE_S and live.planning is None


@pytest.mark.parametrize("verb", ["move", "script", "balance", "stream"])
def test_a_start_that_waits_for_the_setpoint_is_said_and_ends_when_it_is_cancelled(monkeypatch, verb):
    """A `mode idle` or a Release ends its work as it is queued (host/session/leasing.py stamp), a stop-script as it is admitted."""
    s, now = holding(moves_until=None)
    live, start = start_over(monkeypatch, verb, s)
    sleep, said = s.clock.sleep, []

    def sleep_and_cancel(dt: float) -> None:
        sleep(dt)
        if now[0] >= 0.1 and not said:
            said.append(live.planning.state())
            live.planning.work.end("superseded by mode idle")

    s.clock.sleep = sleep_and_cancel
    with pytest.raises(ValueError, match="not run: superseded by mode idle"):
        start()
    assert now[0] < 0.1 + 2 * 0.01 and live.planning is None
    assert said[0]["kind"] == verb and said[0]["stage"] == "waiting for the hold to come to rest"


def test_a_dry_plan_does_not_wait_for_the_setpoint_to_stand():
    """A plan that drives nothing is not certified for an install: it is answered at once, over a hold that still moves."""

    class Planning(Exception):
        """The plan went on: past the machine's own check."""

    def ready():
        raise Planning

    s, now = holding(moves_until=None)
    s.ready = ready
    with pytest.raises(Planning):
        realmove.start(live_stub(session=s), 1, {"type": "move", "target": [0.0] * 6, "speed": 0.5, "dry": True})
    assert now[0] == 0.0
