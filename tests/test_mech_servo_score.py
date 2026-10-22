"""Pure-function checks for mech/servo_score (F6 frame decode, RMS), mech/servo_bench (speed ramp
slope) and mech/singmap (ray directions). No build products or sim stack are needed."""

import math

import numpy as np
import pytest

from bench import metrics as M
from mech.servo_bench import ramp
from mech.servo_score import RPM, F6_ACC, f6, rms
from mech.singmap import directions


def test_f6_frame_decodes_signed_speed_and_slew():
    # acc byte 0 -> no slew limit; b1 bit 7 = forward, low nibble + b2 = 12-bit magnitude
    speed, slew = f6("f6811000")
    assert speed == 272 * RPM and math.isinf(slew)
    speed, slew = f6("f6011010")
    assert speed == -272 * RPM
    assert slew == 20000 / (256 - 0x10) * RPM * F6_ACC


def test_rms_of_empty_is_nan_and_of_values_is_root_mean_square():
    assert math.isnan(rms([]))
    assert rms([3.0, 4.0]) == math.sqrt(12.5)
    assert rms(np.array([-3.0, 4.0])) == math.sqrt(12.5)


def _quadratic(alpha: float, sign: float = 1.0) -> dict:
    # encoder counts of a constant-acceleration spin: v(t) = alpha * t rad/s exactly on the midpoints
    t = np.arange(0.0, 0.3, 0.001)
    return {"t": t, "p": sign * M.CPR / (2 * np.pi) * 0.5 * alpha * t ** 2}


def test_ramp_recovers_the_acceleration_of_a_linear_speed_ramp():
    got = ramp(_quadratic(100.0), 0.0, 0.3, 0.0, 15.0)
    assert got is not None
    alpha, mean_w, ms = got
    assert alpha == pytest.approx(100.0, rel=1e-6)
    assert ms > 0


def test_ramp_takes_the_sign_of_the_target_speed():
    got = ramp(_quadratic(100.0, sign=-1.0), 0.0, 0.3, 0.0, -15.0)
    assert got is not None and got[0] == pytest.approx(100.0, rel=1e-6)


def test_ramp_is_none_when_the_speed_never_reaches_the_target():
    t = np.arange(0.0, 0.3, 0.001)
    d = {"t": t, "p": M.CPR / (2 * np.pi) * 1.0 * t}  # constant 1 rad/s
    assert ramp(d, 0.0, 0.3, 0.0, 15.0) is None


def test_directions_are_the_12_axes_then_unit_vectors():
    d = directions(14, 7)
    assert d.shape == (14, 6)
    assert np.allclose(d[:12], np.concatenate([np.eye(6), -np.eye(6)]))
    assert np.allclose(np.linalg.norm(d[12:], axis=1), 1.0)


def test_directions_truncate_the_axes_and_are_seeded():
    assert np.array_equal(directions(5, 7), np.concatenate([np.eye(6), -np.eye(6)])[:5])
    assert np.array_equal(directions(20, 3), directions(20, 3))
    assert not np.array_equal(directions(20, 3), directions(20, 4))
