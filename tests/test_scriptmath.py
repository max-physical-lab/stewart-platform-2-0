"""host/rules/scriptmath.py: the speed rule (the fastest crank, its acceleration, the slow-down to the caps) and the stretch that does it.
The signals themselves are the routine generators' (tests/test_routine_generators_signals.py)."""

import numpy as np
import pytest

from host.routines.generators import wave
from host.rules import scriptmath
from host.cal.calibrate import HOME

AMP = np.array([5, 5, 10, 3, 3, 4.0])


def _closed(q):
    """The crank of a pose that closes (the poses here do): the guard reads it."""
    assert q is not None
    return q


def test_a_stretched_script_is_the_same_path_in_more_time():
    s = wave.wave(AMP, 0.5, 8)
    k = scriptmath.stretched(s, 2.5)
    assert k.duration == pytest.approx(20) and np.allclose(k.trajectory(5.0), s.trajectory(2.0))
    assert scriptmath.stretched(s, 1.0) is s
    lin = scriptmath.crank_motion(wave.wave([0, 0, 1, 0, 0, 0], 1, 4, ramp=1), np.zeros(6), 200, lambda p: np.radians(p[2]) * np.ones(6))[0]
    assert 0 < lin < 2 * np.pi * 1 * 1.05  # a 1 Hz, 1° sine: at most 2π deg/s


def test_a_stretched_script_keeps_its_push_in_the_same_window_scaled_by_k():
    from host.rules.scriptmath import Script

    push = ((10, 0, 0, 0, 0, 0), 0.1, 0.6)
    s = Script("push", lambda t: np.zeros(6), 1.0, push)
    k = scriptmath.stretched(s, 2.5)
    assert k.push == ((10, 0, 0, 0, 0, 0), pytest.approx(0.25), pytest.approx(1.5)) and k.duration == pytest.approx(2.5)


def test_the_speed_rule_slows_a_fast_script_to_its_cap():
    fast = wave.wave([0, 0, 15, 8, 0, 0], 4, 3, 1, 0, 1)
    got = scriptmath.speed(fast, HOME, 200, 250)
    assert got["cap"] == 250 and got["peak"] > 250 and got["k"] >= got["peak"] / 250 * (1 - 1e-12)  # (more where acceleration binds)
    slow = scriptmath.speed(scriptmath.stretched(fast, got["k"]), HOME, 200, 250)
    assert slow["peak"] <= 250 * 1.02 and slow["k"] == pytest.approx(1.0, abs=0.02)
    assert scriptmath.speed(fast, HOME, 200, 1e9)["cap"] < 1e9  # never above the host's ceiling


def test_a_nan_pose_is_refused_as_out_of_reach_not_slowed_by_one():
    """A NaN pose closes no leg, so crank_motion refuses it as out of reach: never a k = 1 (no slow-down)."""
    from host.rules.scriptmath import Script

    nanpose = Script("nan", lambda t: np.full(6, np.nan), 1.0)
    with pytest.raises(ValueError, match="out of reach"):
        scriptmath.speed(nanpose, HOME, 200, 250)


def test_a_non_finite_crank_motion_is_refused_not_slowed_by_one(monkeypatch):
    """A NaN peak would make max(1.0, peak/cap, …) read as k = 1 (no slow-down): the speed rule refuses it instead.
    A finite pose cannot yield a NaN peak through the kinematics, so crank_motion is stubbed to return one."""
    from host.rules.scriptmath import Script

    monkeypatch.setattr(scriptmath, "crank_motion", lambda *a, **k: (float("nan"), 1.0))
    ok = Script("finite", lambda t: np.zeros(6), 1.0)
    with pytest.raises(ValueError, match="non-finite"):
        scriptmath.speed(ok, HOME, 200, 250)


def test_a_negative_or_non_finite_vmax_is_refused_not_certified_with_no_limit():
    fast = wave.wave([0, 0, 15, 8, 0, 0], 4, 3, 1, 0, 1)
    for bad in (-10, -1e-9, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            scriptmath.speed(fast, HOME, 200, bad)
    assert scriptmath.speed(fast, HOME, 200, 0.0)["cap"] == scriptmath.speed(fast, HOME, 200, None)["cap"]  # 0: the host's ceiling


def test_a_script_is_slowed_to_the_crank_acceleration_cap_and_the_guard_passes_it_at_the_tick():
    """2026-11-30: a script is certified at the acceleration cap too, on its continuous peak (scriptmath.FINE), so the runtime guard
    (AccelGuard, at the host's ticks, from rest and back to it) passes the slowed script whatever the ticks' phase."""
    from host.safety import accel
    from host.rules.dynamics import Dynamics
    from host.base.rate import HOST_HZ
    from core.rig import rig_of

    fast = wave.wave([0, 0, 15, 8, 0, 0], 4, 3, 1, 0, 1)
    got = scriptmath.speed(fast, HOME, HOST_HZ, None)
    assert got["accel"] > accel.A_PLAN and got["k"] == pytest.approx(np.sqrt(got["accel"] / accel.A_PLAN))  # acceleration binds
    slow, crank_q = scriptmath.stretched(fast, got["k"]), Dynamics(rig_of()).crank_q
    for phase in (0.0, 0.37, 0.81):  # where the ticks fall on the script's clock
        g, t = accel.AccelGuard(), 0.0
        for _ in range(3):  # at rest at home before
            g.push(t, _closed(crank_q(np.asarray(HOME, float))))
            t += 1 / HOST_HZ
        for i in range(int(slow.duration * HOST_HZ) + 2):
            g.push(t, _closed(crank_q(HOME + slow.trajectory(min((i + phase) / HOST_HZ, slow.duration)))))
            t += 1 / HOST_HZ
