"""#863: the machine says `on` a tick or more before the host does, and the host's tick that takes it in replaces `host.mode` with a Hold. A motion
installed in that window is gone with `ok` said, so `Session.require_on` (what every drive entry calls) refuses it, or, for a caller outside the
runner's lock, waits for that tick first (`settle`). Measured before: 11 of 56 emulated installs right after `wait("on")` were dropped, each with
`host.power == "enabling"`.

#1833: a start certified from the setpoint (`still`) also waits for a hold's setpoint to stand first: the hold a routine's end or a stop leaves
goes on moving it a while, and the start's install refused a setpoint that moved while it was certified as a machine that moved."""

import threading
from collections import deque
from types import MethodType, SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.cal import zerogate
from host.served import realmodes, realmove, realscripts
from host.served.realsession import ON_SETTLE_S, STILL_FRAMES, Session
from host.base.linkvocab import Status
from host.safety import certify
from host.session import streamverb
from host.session.host import Hold
from tests.certify_support import balance_live
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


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
    return certify.Watch({"kind": "move", "name": "move"})


def holding(*, moves_until: float | None, mode: Any = None):
    """A session on, its host holding (or in `mode`): every FRAME link s of sleeping mirrors a telemetry frame into the setpoint history, the
    setpoint creeping CREEP mm in x until `moves_until` link s (None: never), then standing. Its history starts with frames that moved."""
    now, due = [0.0], [0.0]
    host = host_stub(power="on", lost=None, mode=Hold(np.zeros(6), "script") if mode is None else mode, ticks=deque())

    def frame(moving: bool) -> None:
        if moving:
            host.setpoint = host.setpoint + np.r_[CREEP, 0.0, 0.0, 0.0, 0.0, 0.0]
        host.ticks.append((now[0], host.setpoint.copy()))

    for _ in range(STILL_FRAMES):
        frame(True)

    def sleep(dt: float) -> None:
        now[0] += dt
        while due[0] + FRAME <= now[0] + 1e-9:
            due[0] += FRAME
            frame(moves_until is None or due[0] < moves_until)

    s = session_stub(
        host=host,
        clock=SimpleNamespace(now=lambda: now[0], sleep=sleep),
        machine=resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on")),
        waiting=None,
    )
    return s, now


def test_a_start_waits_for_a_holds_setpoint_to_stand_and_takes_it_once_it_has():
    s, now = holding(moves_until=0.1)
    s.require_on(settle=True, still=start_watch())
    stood = s.host.setpoint.copy()
    judged = list(s.host.ticks)[-STILL_FRAMES:]
    assert all(np.allclose(p, stood) for _, p in judged)
    assert 0.1 < now[0] < 0.1 + STILL_FRAMES * FRAME, now[0]  # past the creep, no longer than its frames take
    s.clock.sleep(10 * FRAME)
    assert np.array_equal(s.host.setpoint, stood)


def test_a_hold_whose_setpoint_never_stands_is_refused_after_the_settle_time():
    s, now = holding(moves_until=None)
    with pytest.raises(ValueError, match="did not come to rest"):
        s.require_on(settle=True, still=start_watch())
    assert ON_SETTLE_S <= now[0] < ON_SETTLE_S + 0.1


def test_a_resting_hold_a_mode_that_drives_and_a_caller_that_does_not_start_are_not_waited_for():
    """A mode that drives is the start's own checks' to refuse ("still moving"); a hold of its own (`mode idle`) is installed on a moving
    setpoint as it is."""
    resting, now = holding(moves_until=0.0)
    resting.clock.sleep(STILL_FRAMES * FRAME)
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
    with pytest.raises(ValueError, match="did not come to rest"):
        start()
    assert now[0] >= ON_SETTLE_S and live.planning is None


@pytest.mark.parametrize("verb", ["move", "script", "balance", "stream"])
def test_a_start_that_waits_for_the_setpoint_is_said_and_ends_when_it_is_cancelled(monkeypatch, verb):
    """A `mode idle` or a Release cancels the session's `planning` as it is queued (host/served/inboxage.py), a stop-script as it runs."""
    s, now = holding(moves_until=None)
    live, start = start_over(monkeypatch, verb, s)
    sleep, said = s.clock.sleep, []

    def sleep_and_cancel(dt: float) -> None:
        sleep(dt)
        if now[0] >= 0.1 and not said:
            said.append(live.planning.state())
            live.planning.cancel("superseded by mode idle")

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
