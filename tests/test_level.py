"""host/rules/level.py: the trim ramp — RAMP fast, RAMP_ACC quick, by the time that passed; under the host's ticks, jittered as the real
machine's are, the commanded crank stays far under the acceleration cap (11-30: a trim stepped per tick read 8,015 deg/s² and the host
stopped)."""

import re
from pathlib import Path

import numpy as np
import pytest

from host.safety.accel import A_LIM, guard_readings
from host.session.host import Host
from hwc.serve.machine.modes import Hold
from host.rules.level import RAMP, RAMP_ACC, TICK_MAX_S, ramp, tick_s
from hwc.motor.linkvocab import Status


def test_the_ramp_is_speed_and_acceleration_limited_and_stops_on_the_target():
    trim, v, t = None, None, 0.0
    want = np.r_[np.radians(-18.1), np.zeros(5)]
    vs = []
    while t < 10:
        trim, v = ramp(trim, want, 1 / 800, v)
        vs.append(float(np.asarray(v)[0]))
        t += 1 / 800
    vs = np.array(vs)
    assert trim is not None and v is not None and trim == pytest.approx(want) and v[0] == 0
    assert np.abs(vs).max() <= RAMP * (1 + 1e-9) and np.abs(np.diff(vs)).max() * 800 <= RAMP_ACC * (1 + 1e-6)
    at, slow = ramp(np.full(6, 1e-6), None, 1 / 800)
    assert ramp(at, None, 1 / 800, slow)[0] is None and ramp(None, None, 1 / 800) == (None, None)


def test_a_target_that_jumps_changes_the_speed_by_no_more_than_the_acceleration():
    """Most often to just ahead of a trim at full speed, at spacings that change: a stop dead on it was 2269 deg/s² in one tick (#1954)."""
    rng = np.random.default_rng(1)
    trim, v, want = np.zeros(6), np.zeros(6), np.zeros(6)
    for _ in range(20_000):
        if rng.random() < 0.02:
            want = np.where(rng.random(6) < 0.7, trim + v * 0.0025 * rng.random(6), rng.uniform(-0.03, 0.03, 6))
        dt = rng.uniform(0.3e-3, 5e-3)
        to, went = ramp(trim, want, dt, v)
        assert to is not None and went is not None
        assert np.abs((to - trim) / dt - went).max() < 1e-9 and np.abs(went - v).max() <= RAMP_ACC * dt * (1 + 1e-6)
        trim, v = to, went


def test_a_tick_moves_the_trim_by_the_time_that_passed_up_to_the_daemons_longest(rig_json):
    """Cut at a shorter span than the daemon's, the simulated host's trim fell behind the daemon's on every tick that came late."""
    grid = (Path(__file__).parents[1] / "rtcore/crates/sp2-core/src/tag_grid.rs").read_text()
    assert re.findall(r"const FILTER_DT_MAX_S: f64 = ([\d.]+)", grid) == [str(TICK_MAX_S)]
    assert [tick_s(t, 1.0, 800.0) for t in (1.02, 9.0, 0.9)] == pytest.approx([0.02, TICK_MAX_S, 0.0])
    assert tick_s(1.0, None, 800.0) == 1 / 800
    h, q = Host(rig_json), np.zeros(6)
    for t in (0.0, 0.001):
        q = h.tick(t, Status(np.full(6, t), q, state="on"))
    h.cal = np.r_[0.0, np.radians(-18.1), np.zeros(4)]
    h.tick(0.021, Status(np.full(6, 0.021), q, state="on"))
    assert h.trim is not None and h.trim[1] == pytest.approx(-RAMP_ACC * 0.02**2)


def test_a_trim_under_jittered_ticks_stays_under_the_acceleration_cap(rig_json):
    """The host's ticks at the real machine's jitter (0.3-1.9 ms apart), an 18° trim of leg 1 while it holds: the guard never trips."""
    h = Host(rig_json)
    h.mode = Hold(np.zeros(6))
    rng = np.random.default_rng(0)
    q = h.q.copy()
    t, ts, qs = 0.0, [], []
    for k in range(int(9 * h.rate)):
        if k == 100:
            h.cal = np.r_[0.0, np.radians(-18.1), np.zeros(4)]
        t += rng.uniform(0.3e-3, 1.9e-3)
        sent = h.tick(t, Status(np.full(6, t), q, state="on"))
        q = sent.copy()
        ts.append(t)
        qs.append(q)
    assert guard_readings(ts, qs)[1].max() <= A_LIM
    assert h.trim is not None and h.trim[1] == pytest.approx(np.radians(-18.1))
