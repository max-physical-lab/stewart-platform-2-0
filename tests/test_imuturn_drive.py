"""Session.wait_driving and host/calrun/imuturn.py step(): the probe's first move must not be lost to the host's tick that takes in the Enable (#833: 4 of 32
emulated runs left leg 0 3° off where it started, because the move was installed before that tick and the tick held the reads over it)."""

import threading
from types import MethodType, SimpleNamespace

import numpy as np
import pytest

from host.base.refused import Refused
from host.calrun import imuturn as T
from host.served.realsession import Session
from host.session.host import Hold


def session(*, host_sees_on_after: int):
    """A session whose machine says `on` at once and whose host takes that in only after `host_sees_on_after` sleeps (the tick's own delay)."""
    now = [0.0]
    host = SimpleNamespace(
        power="off",
        mode=None,
        q=np.zeros(6),
        setpoint=np.zeros(6),
        cancelled=None,
        ik=SimpleNamespace(forward=lambda q, x0: np.asarray(x0, float)),
    )
    sleeps = [0]

    def sleep(dt: float) -> None:
        now[0] += dt
        sleeps[0] += 1
        if sleeps[0] >= host_sees_on_after:
            host.power = "on"

    s = SimpleNamespace(
        host=host,
        clock=SimpleNamespace(now=lambda: now[0], sleep=sleep),
        machine=SimpleNamespace(status=lambda: SimpleNamespace(state="on")),
        wait=lambda state, timeout=20.0: True,
    )
    s.wait_driving = MethodType(Session.wait_driving, s)
    s.runner = SimpleNamespace(lock=threading.RLock(), failed=None)  # (set after: a stub built with runner= is the ratchet's)
    return s, sleeps


def test_the_probe_waits_for_the_host_to_take_the_drives_in_before_its_first_move():
    s, sleeps = session(host_sees_on_after=4)
    assert s.wait_driving(10.0) is True and s.host.power == "on" and sleeps[0] == 4  # (waited for the tick, not just the machine's status)
    s, _ = session(host_sees_on_after=10**6)
    assert s.wait_driving(0.5) is False  # (a host that never takes it in: the probe says the drives did not come on)


def test_a_move_the_host_dropped_is_refused_not_gone_on_with():
    """The Nudge installed, then a transition's hold over it: nothing moved, and the probe's return step would carry the leg 3° past where it stood."""
    s, _ = session(host_sees_on_after=0)
    real = s.clock.sleep

    def sleep(dt: float) -> None:
        real(dt)
        s.host.mode = Hold(np.zeros(6))  # (the tick that took the Enable in)
        s.host.cancelled = "Nudge cancelled at t=7.8 s: the machine was stopped"

    s.clock.sleep = sleep
    with pytest.raises(Refused, match=r"the move was dropped before it ran \(Nudge cancelled"):
        T.step(s, np.radians([3.0, 0, 0, 0, 0, 0]), lambda: False)


def test_a_move_that_ran_is_not_refused():
    s, _ = session(host_sees_on_after=0)
    T.step(s, np.radians([3.0, 0, 0, 0, 0, 0]), lambda: False)
    assert isinstance(s.host.mode, T.Nudge)
