"""A plate that trembles goes farther than its motion needs (host/base/steady.py), and a ball test it plays is failed for it, whatever the ball did."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from control.balltests import START_S, program
from host.base.rate import HOST_HZ
from host.base.steady import SPARE_MAX, travel
from host.safety.trialmeter import Meter, Trial
from host.session.host import Host, Mode
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame


def circling(t: np.ndarray, shake_deg: float, hz: float) -> np.ndarray:
    """A tilt of 3 deg going round every 2 s, with a shake of `shake_deg` on its roll."""
    return np.column_stack(
        [3 * np.cos(math.pi * t) + shake_deg * np.sin(2 * math.pi * hz * t), 3 * np.sin(math.pi * t)]
    )


def test_the_way_of_a_steady_motion_is_all_needed_and_a_shake_adds_its_own_whatever_its_frequency():
    t = np.sort(np.random.default_rng(0).uniform(0.0, 10.0, 6000))  # (ticks are not even)
    steady = travel(t, circling(t, 0.0, 9.0))
    assert steady is not None and abs(steady.spare) < 0.1 and steady.share == pytest.approx(1.0, abs=0.01)
    for hz in (9.0, 14.0, 25.0):
        still = travel(t, circling(t, 0.1, hz) - circling(t, 0.0, hz))
        assert still is not None and still.spare == pytest.approx(4 * 0.1 * hz, rel=0.1)  # (4 amplitudes a turn)
    assert travel(t[:3], np.zeros((3, 2))) is None


def drive(host: Host, mode: Mode, secs: float) -> None:
    frame = mode.frame
    assert frame is not None
    for i in range(round(secs * HOST_HZ)):
        t = 52.0 + i / HOST_HZ
        if i * 120 // HOST_HZ != (i - 1) * 120 // HOST_HZ:
            frame(Frame(t - 0.024, t, None, np.zeros(2)), host)
        mode.pose(t, host)


@pytest.mark.parametrize(("shake_deg", "hz"), [(0.0, 13), (0.3, 13), (0.007, 40)])
def test_a_ball_test_kept_by_a_shaking_plate_is_failed_for_the_shaking(
    rig_json: dict[str, Any], shake_deg: float, hz: int
):
    p = program("F1", 0)
    m = Meter(Trial("balance", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6))
    assert p.path is not None

    def law(t: float, _state: dict[str, Any]) -> np.ndarray:
        # At 40 Hz this shake passes if only the orders made with a new frame reach the meter.
        if hz == 40:
            return np.array([0, 0, 0, shake_deg * math.sin(2 * math.pi * hz * t), 0, 0])
        roll, pitch = circling(np.array([t]), shake_deg, hz)[0]
        return np.array([0, 0, 0, roll, pitch, 0])

    host, ball = Host(rig_json), BALLS["tennis"]
    balance = Balance(law, ball.k, ball.radius_mm, Camera(rig_json))
    balance.on_pose = m.lean
    drive(host, balance, p.secs)
    for t in np.arange(0.0, p.secs, 0.02):
        m.see(52.0 + t, p.path.at(t)[0])
    got = m.tested("done")
    assert got is not None
    v = got["verdict"]
    assert v["ok"] is (shake_deg == 0.0)
    if shake_deg:
        assert v["fail"]["why"] == "shakes" and v["fail"]["value"] > SPARE_MAX
