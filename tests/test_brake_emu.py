"""#347: a stop brakes a moving emulated machine within the acceleration limit, and a still host holds.

The retired Python runner's abrupt-stop guard is covered by firmware/g474/test/ut_admit.c
`crank_accel_resets_after_enable_admit_reset_and_host_quiet`, Rust's
`halting_holds_the_trip_until_the_next_driven_tick_and_link_drop_invariants`, and `tests/test_trip_doubt_daemon_emu.py`.
The moving-trim freeze is covered by Rust's `stop_freezes_a_moving_trim_with_bounded_deceleration`
and `trim_freeze_on_stop_unfreeze_on_motion_and_offline_cal_zero` in engine_zero_alloc.rs.
"""

import math

import numpy as np
import pytest

from host.served import sessionopen
from host.safety.accel import A_LIM
from host.session import machsel
from hwc.serve.machine.brake import Brake, stop_mode
from hwc.serve.machine.modes import Follow, Hold
from tests.emufix import SCALE, commanded_accel, powered, sent_with_status
from tests.livestub import started


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = sessionopen.open_session(machsel.parse("emu"), scale=SCALE, emu=powered({"seed": 3}), prepare=False)
    try:
        yield s
    finally:
        s.close()


def _drive(s) -> None:
    """On, then a roll swing from where it holds (12 deg peak to peak at 0.8 Hz, from rest: the cranks at tens of deg/s, its acceleration far
    under the cap) for a quarter period."""
    s.clock.sleep(3.0)
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    with s.runner.lock:
        x0 = np.array(s.host.setpoint, float)

    def swing(u):
        s.swung = u  # (the swing's phase at the newest tick: _fast reads it under the lock)
        return x0 + np.array([0, 0, 0, 6 * (1 - math.cos(2 * math.pi * 0.8 * u)), 0, 0])

    started(s.runner, Follow(swing))
    s.clock.sleep(0.31)  # (its fastest: a quarter period)


def test_a_stop_brakes_within_the_cap_and_the_host_lives(emu):
    s = emu
    _drive(s)
    with sent_with_status(s) as rows:  # (the angles sent, on either runner: the daemon's tape on rtcore, #1284)
        with s.runner.lock:
            s.runner.orders.hold(None)
            m = s.host.mode
        assert isinstance(m, Brake) and m.T > 0
        s.clock.sleep(0.5)
    got = commanded_accel(rows)
    assert s.runner.failed is None, s.runner.failed
    assert got and max(got) < A_LIM, max(got)
    with s.runner.lock:
        assert stop_mode(s.host, None, A_LIM) is m  # a second stop keeps the brake (its end does not move)
        a, b = s.host.ticks[-2][1], s.host.ticks[-1][1]
    assert np.abs(np.asarray(a) - np.asarray(b)).max() < 1e-9  # at rest
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)


def test_a_still_host_is_held_not_braked(emu):
    s = emu
    s.clock.sleep(3.0)
    s.drive_power("enable")
    assert (
        s.wait_driving()
    )  # (on, and the host's tick has taken it in: a motion installed before that tick is dropped, #863)
    s.clock.sleep(0.3)
    with s.runner.lock:
        m = stop_mode(s.host, None, A_LIM)
    assert type(m) is Hold
