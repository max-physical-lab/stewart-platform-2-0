"""X68: the real machine's crank acceleration cap, one rule (host/safety/accel.py) for host.server's safety layer (unify-plan P1.14a)."""

from __future__ import annotations

from host.safety.accel import A_CLEAN_OBS, A_LIM, A_MOTOR_BOUND, A_SLIP_OBS, within


def test_the_cap_is_the_clean_level_under_the_lowest_slip():
    assert A_LIM == A_CLEAN_OBS == 5000.0 < A_SLIP_OBS < A_MOTOR_BOUND
    assert within(5000.0) and not within(5000.1) and not within(A_SLIP_OBS)


def test_the_z_pulse_levels_land_on_either_side():
    """The 2026-11-29 camera-judged z-pulses: V 150 deg/s, A = 2V²/a. a = 9° is 5,000 (clean); a = 7.5° is 6,000 (slipped)."""
    assert within(2 * 150.0**2 / 9.0) and not within(2 * 150.0**2 / 7.5)
