"""#1479: a stop's brake (hwc.serve.machine.brake stop_mode) reads the command's velocity from the host's last two ticks. A host already in
Hold has none: when the runner puts it in Hold at the measured pose (rtcore/crates/sp2-daemon/src/rt_loop.rs), its next tick steps the setpoint
from the command to that pose, and a stop then (the watchdog's, host/served/realwatch.py) read the step as a velocity and braked along it: a
3 mm step braked 72 mm on (27.6 deg of crank), and on EMU the setpoint went to z -31.35 mm on a move from z -0.08 to +5.9 (job 32834,
the runner's hold first). Two ticks close in time at a move's pace (the other candidate) brake no further than the pace allows. No hold's
target is sent to the daemon (host/served/orders.py): it is told to hold, and stays where its own command stopped."""

from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np
import pytest

from core.rig import rig_of
from host.rules.dynamics import model_for
from host.safety.accel import A_LIM
from host.served.realmove import Go
from hwc.serve.machine.brake import BRAKE_SHARE, Brake, stop_mode
from host.session.host import Host
from hwc.serve.machine.modes import Hold

DT = 1.0 / 400.0  # s: one host tick
STEP = 3.0  # mm: a one-tick step of the setpoint (the measured pose behind the command after a hold)


@pytest.fixture(scope="module")
def bound() -> float:
    """deg: the most a brake may take a crank off its path (brake.py), at the planner's ceiling."""
    v = float(model_for(rig_of()).crank_speed_max)
    return v * v / (2 * BRAKE_SHARE * A_LIM)


def _host(dz: float, dt: float, mode: Any) -> Host:
    """A host whose last two ticks went dz mm in z over dt s, ending at home, in `mode`."""
    h = Host(rig_of(), 400.0)
    x1 = np.zeros(6)
    x0 = x1 - np.array([0.0, 0.0, dz, 0.0, 0.0, 0.0])
    h.q = h.ik.solve(x1, h.q)
    h.setpoint = x1.copy()
    h.ticks = deque([(1.0, x0), (1.0 + dt, x1)])
    h.mode = mode
    return h


def _off(h: Host, pose: Any) -> float:
    """deg: how far `pose` takes the cranks from the last tick's."""
    q1 = h.ik.solve(np.asarray(h.ticks[-1][1], float), h.q)
    return float(np.degrees(np.abs(h.ik.solve(np.asarray(pose, float), q1) - q1)).max())


def _go() -> Any:
    return Go.__new__(Go)  # (a move under way: stop_mode reads only its label)


def test_a_stop_at_a_moves_pace_brakes_within_its_bound(bound: float) -> None:
    h = _host(50.0 * DT, DT, _go())  # 50 mm/s
    assert _off(h, stop_mode(h, None, A_LIM).target) <= bound


def test_ticks_close_in_time_at_a_moves_pace_brake_no_further_than_that_pace() -> None:
    """The second candidate on #1479: two ticks 10 µs apart. At the same pace the pair is the same velocity: no larger brake."""
    h, ref = _host(50.0 * 1e-5, 1e-5, _go()), _host(50.0 * DT, DT, _go())
    assert (
        _off(h, stop_mode(h, None, A_LIM).target) <= _off(ref, stop_mode(ref, None, A_LIM).target) * (1 + 1e-6) + 1e-9
    )


def test_a_brake_takes_the_fastest_crank_of_the_last_two_ticks() -> None:
    """A plate that tilts and speeds up: its cranks turn at different speeds, and the ticks before the last two were slower."""
    h = _host(0.0, DT, _go())
    x0, x1 = np.zeros(6), np.array([0.0, 0.0, 0.05, 0.1, 0.0, 0.0])
    h.setpoint = x1.copy()
    h.ticks = deque([(1.0 - 20 * DT, x0), (1.0 - DT, x0), (1.0, x1)])
    turned = np.degrees(np.abs(h.ik.solve(x1, h.q) - h.ik.solve(x0, h.q)))
    assert turned.max() > 1.5 * turned.min()
    m = stop_mode(h, None, A_LIM)
    assert isinstance(m, Brake)
    assert m.T == pytest.approx(turned.max() / DT / (BRAKE_SHARE * A_LIM), rel=1e-6) and np.allclose(
        m.u0, (x1 - x0) / DT
    )


def test_a_host_put_in_hold_at_a_pose_one_tick_away_is_held_there() -> None:
    """The first candidate: the runner put the host in Hold at the measured pose STEP mm from the command (rtcore/crates/sp2-daemon/src/rt_loop.rs). It is
    held already: its stop is that hold, not a brake read from the step."""
    held = Hold(np.zeros(6), "idle")
    h = _host(STEP, DT, held)
    m = stop_mode(h, "move", A_LIM)
    assert not isinstance(m, Brake), (m.target, m.u0, m.T)
    assert np.array_equal(m.target, held.target) and m.label == "move"
