"""#863: the machine says `on` a tick or more before the host does, and the host's tick that takes it in replaces `host.mode` with a Hold. A motion
installed in that window is gone with `ok` said, so `Session.require_on` (what every drive entry calls) refuses it, or, for a caller outside the
runner's lock, waits for that tick first (`settle`). Measured before: 11 of 56 emulated installs right after `wait("on")` were dropped, each with
`host.power == "enabling"`."""

import threading
from types import MethodType, SimpleNamespace
from typing import Any, cast

import pytest

from host.served.realsession import ON_SETTLE_S, Session
from host.session.host import Hold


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
