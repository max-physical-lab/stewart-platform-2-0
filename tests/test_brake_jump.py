"""#1479: a stop's brake (host/session/brake.py stop_mode) reads the command's velocity from the host's last two ticks. A host already in
Hold has none: when the runner puts it in Hold at the measured pose (rtcore/crates/sp2-daemon/src/rt_loop.rs), its next tick steps the setpoint
from the command to that pose, and a stop then (the watchdog's, host/served/realhold.py) read the step as a velocity and braked along it: a
3 mm step braked 72 mm on (27.6 deg of crank), and on EMU the setpoint went to z -31.35 mm on a move from z -0.08 to +5.9 (job 32834,
the runner's hold first). Two ticks close in time at a move's pace (the other candidate) brake no further than the pace allows. The daemon
runner sends no hold's target (host/served/rtrun.py _step_hold): the daemon is told to hold, and stays where its own command stopped."""

from __future__ import annotations

from collections import deque
from typing import Any, cast

import numpy as np
import pytest

from core.rig import rig_of
from host.rules.dynamics import model_for
from host.safety.accel import A_LIM
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.brake import BRAKE_SHARE, Brake, stop_mode
from host.session.host import Hold, Host
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock
from tests.waiting import wait_until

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
    assert _off(h, stop_mode(h).target) <= bound


def test_ticks_close_in_time_at_a_moves_pace_brake_no_further_than_that_pace() -> None:
    """The second candidate on #1479: two ticks 10 µs apart. At the same pace the pair is the same velocity: no larger brake."""
    h, ref = _host(50.0 * 1e-5, 1e-5, _go()), _host(50.0 * DT, DT, _go())
    assert _off(h, stop_mode(h).target) <= _off(ref, stop_mode(ref).target) * (1 + 1e-6) + 1e-9


def test_a_brake_takes_the_fastest_crank_of_the_last_two_ticks() -> None:
    """A plate that tilts and speeds up: its cranks turn at different speeds, and the ticks before the last two were slower."""
    h = _host(0.0, DT, _go())
    x0, x1 = np.zeros(6), np.array([0.0, 0.0, 0.05, 0.1, 0.0, 0.0])
    h.setpoint = x1.copy()
    h.ticks = deque([(1.0 - 20 * DT, x0), (1.0 - DT, x0), (1.0, x1)])
    turned = np.degrees(np.abs(h.ik.solve(x1, h.q) - h.ik.solve(x0, h.q)))
    assert turned.max() > 1.5 * turned.min()
    m = stop_mode(h)
    assert isinstance(m, Brake)
    assert m.T == pytest.approx(turned.max() / DT / (BRAKE_SHARE * A_LIM), rel=1e-6) and np.allclose(
        m.u0, (x1 - x0) / DT
    )


def test_a_host_put_in_hold_at_a_pose_one_tick_away_is_held_there() -> None:
    """The first candidate: the runner put the host in Hold at the measured pose STEP mm from the command (rtcore/crates/sp2-daemon/src/rt_loop.rs). It is
    held already: its stop is that hold, not a brake read from the step."""
    held = Hold(np.zeros(6), "idle")
    h = _host(STEP, DT, held)
    m = stop_mode(h, "move")
    assert not isinstance(m, Brake), (m.target, m.u0, m.T)
    assert np.array_equal(m.target, held.target) and m.label == "move"


class _Client:
    """The daemon's client as RtRunner._forward_mode drives it: what it sent."""

    connected = True

    def __init__(self) -> None:
        self.poses: list[list[float]] = []
        self.rpcs: list[str] = []

    def send_pose_target(self, pose: list[float], ttl: float) -> None:
        self.poses.append(pose)

    def rpc(self, name: str, *args: Any, **kw: Any) -> None:
        self.rpcs.append(name)


def test_the_daemon_runner_sends_a_stopped_hold_as_a_hold_and_no_pose() -> None:
    """The daemon path: the runner held the host at the measured pose, one tick STEP mm from the command; the watchdog then stops the run
    (realhold.py: stop_mode(host, label)). The daemon is told to hold, once, and never sent a pose (rtrun.py _step_hold): neither the step's
    brake nor the measured pose can move the plate from where the command stands."""
    h = _host(STEP, DT, Hold(np.zeros(6), "idle"))
    h.power = "on"
    machine = MachineStub()
    client = _Client()
    machine.client = cast(Any, client)
    runner = RtRunner(h, cast(Any, machine), ManualClock(), rate=400.0)
    with runner.lock:
        h.mode = stop_mode(h, "move")
    runner.start()  # (its sync loop forwards the host's mode to the daemon client)
    try:
        wait_until(lambda: "hold" in client.rpcs, 2.0, "the daemon's hold")
        passes = runner.beat_at
        wait_until(lambda: runner.beat_at != passes, 2.0, "another pass of the runner's loop")
    finally:
        runner.stop()
    assert client.rpcs.count("hold") == 1 and client.poses == [], (client.rpcs, client.poses)
