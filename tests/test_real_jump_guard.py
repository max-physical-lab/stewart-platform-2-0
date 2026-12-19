"""rtcore/crates/sp2-core/src/safety/accel.rs's jump guard: with the drives on, angles that jump from what the drives read (first tick) or from the last tick's are
told to nothing: the drives are told stop (braked, holding) and the runner is dead. 2026-11-27: Enable sent each crank its whole trim at once."""

from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.base.linkvocab import Status
from host.served.rtrun import RtRunner
from tests.manualclock import ManualClock
from tests.machinestub import MachineStub


class Machine(MachineStub):
    def __init__(self, state="on"):
        super().__init__()
        self.read, self.state, self.sent, self.stopped = np.zeros(6), state, [], False

    def status(self):
        return Status(np.zeros(6), self.read, state=self.state)

    @property
    def msg(self):  # (the G474's own latest STATUS: here the same state, ServedMachine.msg)
        return SimpleNamespace(status=self.status())

    def send(self, q, t=None):
        self.sent.append(np.array(q))

    def power(self, action, leg=None):
        self.stopped = action == "stop"


class Host:
    mode = None  # no pose mode (the runner's host protocol)

    def __init__(self, *outs):
        self.outs, self.rebased = list(outs), 0  # (the real Host counts its rebases: host/session/host.py)

    def tick(self, t, st):
        return self.outs.pop(0)


def runner(machine, *outs):
    return RtRunner(cast(Any, Host(*outs)), machine, cast(Any, ManualClock()))


def test_a_first_tick_with_the_drives_on_that_jumps_from_what_they_read_is_told_to_nothing():
    m = Machine()
    r = runner(m, np.full(6, np.radians(9.5)))
    try:
        r.tick(0.0)
        raise AssertionError("not refused")
    except RuntimeError as e:
        assert "jumped" in str(e)
    assert not m.sent


def test_a_jump_between_two_ticks_is_told_to_nothing_and_a_slow_move_is_not():
    m = Machine()
    ok = [np.full(6, np.radians(0.5 * k)) for k in range(5)]  # 0.5° a tick
    r = runner(m, *ok, np.full(6, np.radians(10)))
    for _ in ok:
        r.tick(0.0)
    assert len(m.sent) == 5
    try:
        r.tick(0.0)
        raise AssertionError("not refused")
    except RuntimeError:
        pass
    assert len(m.sent) == 5


def test_off_nothing_is_judged():
    m = Machine(state="off")
    r = runner(m, np.full(6, 1.0), np.zeros(6))
    r.tick(0.0)
    r.tick(0.0)
    assert len(m.sent) == 2


def test_a_non_finite_angle_with_the_drives_on_is_told_to_nothing_it_would_pass_a_gap_greater_than_check():
    for bad in (np.nan, np.inf):
        m = Machine()
        q = np.zeros(6)
        q[2] = bad
        r = runner(m, q)
        try:
            r.tick(0.0)
            raise AssertionError("not refused")
        except RuntimeError as e:
            assert "jumped" in str(e)
        assert not m.sent


def test_off_a_non_finite_angle_is_not_judged_the_host_follows_encoders_a_booting_machine_has_none():
    m = Machine(state="off")
    r = runner(m, np.full(6, np.nan))
    r.tick(0.0)
    assert len(m.sent) == 1


def test_a_starved_tick_judges_the_step_by_the_time_since_the_last_sent_not_by_one_tick():
    """2026-12-01 on felix at load 27: 22 ms between two ticks inside a planned move; the next point of the same
    trajectory was 3.5° on, which per tick run killed the host mid-move. Per tick elapsed (JUMP a tick) it is
    sent; the same step one tick after the last is still told to nothing."""
    dt = 1 / 800
    m = Machine()
    late = np.full(6, np.radians(3.5))
    r = runner(m, np.zeros(6), late)
    r.tick(0.0)
    r.tick(0.022)  # 17.6 ticks late: 3.5° is under 17.6 × 2°
    assert len(m.sent) == 2
    m = Machine()
    r = runner(m, np.zeros(6), late)
    r.tick(0.0)
    try:
        r.tick(dt)
        raise AssertionError("not refused")
    except RuntimeError as e:
        assert "jumped" in str(e)
    assert len(m.sent) == 1


def test_the_elapsed_allowance_stops_at_the_firmware_playout_horizon():
    """Past FW_HOLD (25 ms) the G474 holds its last frame: a long stall allows no more than 20 ticks (40°), so a target
    far from the last sent after a 1 s freeze is still a jump (the uncapped rule allowed 1600°)."""
    m = Machine()
    r = runner(m, np.zeros(6), np.full(6, np.radians(45.0)))
    r.tick(0.0)
    try:
        r.tick(1.0)
        raise AssertionError("not refused")
    except RuntimeError as e:
        assert "jumped" in str(e)
