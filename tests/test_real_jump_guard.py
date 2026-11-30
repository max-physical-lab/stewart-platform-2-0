"""host/served/realrun.py's jump guard: with the drives on, angles that jump from what the drives read (first tick) or from the last tick's are
told to nothing: the drives are told stop (braked, holding) and the runner is dead. 2026-11-27: Enable sent each crank its whole trim at once."""

from typing import Any, cast

import numpy as np

from host.machine import Status
from host.served.realrun import RealRunner


class Clock:
    def now(self):
        return 0.0


class Machine:
    def __init__(self, state="on"):
        self.read, self.state, self.sent, self.stopped = np.zeros(6), state, [], False

    def status(self):
        return Status(np.zeros(6), self.read, state=self.state)

    def send(self, q, t):
        self.sent.append(np.array(q))

    def power(self, action):
        self.stopped = action == "stop"


class Host:
    def __init__(self, *outs):
        self.outs = list(outs)

    def tick(self, t, st):
        return self.outs.pop(0)


def runner(machine, *outs):
    return RealRunner(cast(Any, Host(*outs)), machine, cast(Any, Clock()))


def test_a_first_tick_with_the_drives_on_that_jumps_from_what_they_read_is_told_to_nothing():
    m = Machine()
    r = runner(m, np.full(6, np.radians(9.5)))
    try:
        r._tick(0.0)
        raise AssertionError("not refused")
    except RuntimeError as e:
        assert "jumped" in str(e)
    assert not m.sent


def test_a_jump_between_two_ticks_is_told_to_nothing_and_a_slow_move_is_not():
    m = Machine()
    ok = [np.full(6, np.radians(0.5 * k)) for k in range(5)]  # 0.5° a tick
    r = runner(m, *ok, np.full(6, np.radians(10)))
    for _ in ok:
        r._tick(0.0)
    assert len(m.sent) == 5
    try:
        r._tick(0.0)
        raise AssertionError("not refused")
    except RuntimeError:
        pass
    assert len(m.sent) == 5


def test_off_nothing_is_judged():
    m = Machine(state="off")
    r = runner(m, np.full(6, 1.0), np.zeros(6))
    r._tick(0.0)
    r._tick(0.0)
    assert len(m.sent) == 2


def test_a_non_finite_angle_with_the_drives_on_is_told_to_nothing_it_would_pass_a_gap_greater_than_check():
    for bad in (np.nan, np.inf):
        m = Machine()
        q = np.zeros(6)
        q[2] = bad
        r = runner(m, q)
        try:
            r._tick(0.0)
            raise AssertionError("not refused")
        except RuntimeError as e:
            assert "jumped" in str(e)
        assert not m.sent


def test_off_a_non_finite_angle_is_not_judged_the_host_follows_encoders_a_booting_machine_has_none():
    m = Machine(state="off")
    r = runner(m, np.full(6, np.nan))
    r._tick(0.0)
    assert len(m.sent) == 1
