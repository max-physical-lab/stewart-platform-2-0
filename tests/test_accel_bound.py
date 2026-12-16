"""The real machine's crank acceleration cap, one rule (host/safety/accel.py) for host.server's safety layer."""

from __future__ import annotations

import numpy as np

from host.rules.level import RAMP_ACC, ramp
from host.safety.accel import (
    A_CLEAN_OBS,
    A_LIM,
    A_MOTOR_BOUND,
    A_PLAN,
    A_SLIP_OBS,
    A_TRIM,
    AccelGuard,
    plannable,
    within,
)


def test_the_cap_is_the_clean_level_under_the_lowest_slip():
    assert A_LIM == A_CLEAN_OBS == 5000.0 < A_SLIP_OBS < A_MOTOR_BOUND
    assert within(5000.0) and not within(5000.1) and not within(A_SLIP_OBS)


def test_the_z_pulse_levels_land_on_either_side():
    """The 2026-11-29 camera-judged z-pulses: V 150 deg/s, A = 2V²/a. a = 9° is 5,000 (clean); a = 7.5° is 6,000 (slipped)."""
    assert within(2 * 150.0**2 / 9.0) and not within(2 * 150.0**2 / 7.5)


def test_a_plan_at_its_room_under_a_ramping_trim_is_within_the_guard():
    """12-01 (real machine, 11-30 17:23Z): a move planned at A_LIM under a Vision Follow trim read 5,057 = 5,000 + 57 (the trim's
    RAMP_ACC) and the host stopped. The cap is split: plans get A_PLAN, the trim A_TRIM, so their sum is the guard's A_LIM. Here
    the worst case: a crank accelerating at A_PLAN while the trim starts toward a large correction the same way, at the host's tick."""
    assert (
        A_PLAN + A_TRIM == A_LIM and np.degrees(RAMP_ACC) == A_TRIM and plannable(A_PLAN) and not plannable(A_PLAN + 1)
    )
    rate, n = 800.0, 200
    for room, ok in ((A_PLAN, True), (A_LIM, False)):
        g, trim, v = AccelGuard(), np.zeros(6), None
        for k in range(n):
            t = k / rate
            trim, v = ramp(trim, np.full(6, 0.3), 1 / rate, v)  # a knocked leg's 17° correction, ramping from rest
            plan = np.radians(0.5 * room * t * t) * np.ones(6)
            if ok:
                g.push(t, plan + trim)
            else:
                try:
                    g.push(t, plan + trim)
                except RuntimeError:
                    break
        else:
            assert ok, "a plan at A_LIM under a ramping trim must trip the guard (the 11-30 stop)"


def test_guard_readings_of_a_recorded_path_are_the_guards_own():
    """evals' measure (guard_readings) reads a recorded crank path exactly as AccelGuard.push reads it live, on uneven ticks."""
    from host.safety.accel import guard_readings

    rng = np.random.default_rng(3)
    t = np.cumsum(rng.choice([0.0012, 0.0013, 0.0025, 0.0001], size=60))
    q = np.cumsum(rng.normal(0, 2e-7, (60, 6)), axis=0)  # within the cap: a trip ends the live reading's sequence
    g, live = AccelGuard(), []
    for ti, qi in zip(t, q, strict=True):
        g.push(ti, qi)
        if g.a is not None:
            live.append(g.a.copy())
    v, a = guard_readings(t, q)
    assert a.shape == (58, 6) and v.shape == (59, 6)
    assert np.allclose(a, np.array(live), rtol=1e-12, atol=0)
