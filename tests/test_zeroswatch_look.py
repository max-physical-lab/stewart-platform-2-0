"""The tilt watch's look against the kinematics (#992): the measured threshold, the CAD-FK residual, the motion term, and the refusals."""

from __future__ import annotations

import math

import numpy as np
import pytest

from core.rig import rig_of
from core.units import G_MM
from host.base.rigdata import PARK_POSE
from host.cal import imucal
from host.rules import zeroswatch
from kin.crank import CrankIK, pose_of, pose_rotation

ik = CrankIK(rig_of())
T = np.linspace(0.0, 1.0, 101)  # one look: 1 s at 100 Hz
TILT = (4.0, -3.0, 6.0)  # deg roll, pitch, yaw: a tilted pose the crank closes at
Z = 100.0  # mm: the platform's height
SENSOR_AXES = pose_rotation(
    0.0, 0.0, 30.0
)  # the sensor's axes in the plate frame: a proper rotation, so the frame handling is tested
LEVEL = np.radians([0.4, -0.3])  # rad: the base's tilt, so the vertical is not z
LEVER = np.array([12.0, -8.0, 3.0])  # mm: the IMU's place on the plate


def _cal(lever: np.ndarray | None = LEVER) -> imucal.Cal:
    """An IMU calibration with unit gain and no bias: its reading is its axes' own specific force."""
    return imucal.Cal(
        A=SENSOR_AXES,
        ka=np.ones(3),
        ba=np.zeros(3),
        level=LEVEL,
        r_mm=None if lever is None else np.asarray(lever, float),
    )


def _reading(cal: imucal.Cal, rot: np.ndarray, accel_mm: np.ndarray | None = None) -> np.ndarray:
    """What the accelerometer reads (g, its axes) on a plate at rotation `rot` whose IMU accelerates at `accel_mm` (mm/s², base frame)."""
    accel = np.zeros(3) if accel_mm is None else np.asarray(accel_mm, float)
    return cal.A.T @ (rot.T @ (cal.up + accel / G_MM))


def _tile(q, f):
    return np.tile(q, (len(T), 1)), np.tile(f, (len(T), 1))


def test_the_threshold_is_the_measured_1p5_deg_and_the_watch_defaults_to_it():
    assert zeroswatch.THRESHOLD_DEG == 1.5
    assert zeroswatch.Watch().threshold_deg == zeroswatch.THRESHOLD_DEG


def test_a_healthy_plate_at_rest_reads_no_tilt_at_a_tilted_pose():
    cal = _cal()
    rot = pose_rotation(*TILT)
    q, f = _tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), _reading(cal, rot))
    r = zeroswatch.look_residual_deg(cal, ik, T, q, f, fresh=True)
    assert r < 0.01, r


def test_a_healthy_plate_parked_reads_no_tilt_though_pose_0_is_too_far_for_newton():
    """At the park pose (z 135, the cranks ~64 deg from pose 0's) Newton from pose 0 does not converge: the look read `unclosed` there, the
    whole time the machine sat parked (REAL, 12-14). The far seeds (rigdata.FK_SEEDS) close it, as the host's own FK does."""
    cal = _cal()
    rot = pose_rotation(1.0, -0.5, 0.0)
    q, f = _tile(ik.solve(pose_of(rot, PARK_POSE[:3])), _reading(cal, rot))
    with pytest.raises(ValueError):
        ik.forward(q[0])  # (the premise: from pose 0 alone it does not close)
    r = zeroswatch.look_residual_deg(cal, ik, T, q, f, fresh=True)
    assert r < 0.01, r


def test_zero_mean_accelerometer_noise_on_a_still_level_plate_does_not_read_as_tilt():
    """The look averages the vectors before the angle (#994). A per-sample angle under 0.1 g zero-mean noise is ~6 deg and always positive, so
    averaging angles would read a still plate as tilted; the mean vector's angle is ~0.5 deg (the noise over 200 reads, ~0.007 g per axis)."""
    cal = _cal()
    rot = np.eye(3)
    t200 = np.linspace(0.0, 1.0, 201)  # 1 s at 200 Hz
    q = np.tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), (len(t200), 1))
    noise = np.random.default_rng(0).normal(0.0, 0.1, (len(t200), 3))  # g
    f = _reading(cal, rot) + noise
    r = zeroswatch.look_residual_deg(cal, ik, t200, q, f, fresh=True)
    assert r < 1.0, r


def test_a_ten_degree_one_leg_zero_error_reads_past_the_threshold_at_every_leg_and_sign():
    cal = _cal()
    rot = pose_rotation(*TILT)
    q0 = ik.solve(pose_of(rot, [0.0, 0.0, Z]))
    f = _reading(cal, rot)
    seen = {}
    for leg in range(6):
        for sign in (+1.0, -1.0):
            q = q0.copy()
            q[leg] += sign * np.radians(10.0)
            qt, ft = _tile(q, f)
            seen[(leg, sign)] = zeroswatch.look_residual_deg(cal, ik, T, qt, ft, fresh=True)
    assert all(math.isfinite(r) for r in seen.values()), seen
    assert min(seen.values()) > zeroswatch.THRESHOLD_DEG, {k: round(v, 3) for k, v in seen.items()}


def test_the_platforms_own_motion_is_subtracted_so_a_moving_plate_is_not_tilt():
    """The look compares mean vectors, so a sway averages out over whole cycles: the motion term matters where a look's mean acceleration is
    nonzero. Half a 1 Hz sway over 0.5 s has a mean of ~0.026 g along x: subtracted, it reads no tilt; left in the prediction only, ~1.5 deg."""
    cal = _cal()
    rot = pose_rotation(*TILT)
    w = 2.0 * np.pi  # rad/s: a 1 Hz sway along the plate's x
    th = np.linspace(0.0, 0.5, 101)  # s: half a cycle, at 200 Hz
    x = 10.0 * np.sin(w * th)  # mm
    q = np.array([ik.solve(pose_of(rot, [xi, 0.0, Z])) for xi in x])
    accel = np.zeros((len(th), 3))
    accel[:, 0] = -w * w * x  # mm/s²: the sway's own acceleration, which the IMU reads with gravity
    f = np.array([_reading(cal, rot, a) for a in accel])
    r = zeroswatch.look_residual_deg(cal, ik, th, q, f, fresh=True)
    assert r < 0.05, r
    # the same FK with the sway's acceleration missing from the reading: the mismatch the look would show had the term not been subtracted
    still = np.tile(_reading(cal, rot), (len(th), 1))
    assert zeroswatch.look_residual_deg(cal, ik, th, q, still, fresh=True) > 1.0


def test_a_stale_calibration_is_refused_not_judged():
    cal = _cal()
    rot = pose_rotation(*TILT)
    q, f = _tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), _reading(cal, rot))
    with pytest.raises(ValueError, match="stale"):
        zeroswatch.look_residual_deg(cal, ik, T, q, f, fresh=False)


def test_no_lever_arm_is_refused_not_judged():
    cal = _cal(lever=None)
    rot = pose_rotation(*TILT)
    q, f = _tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), _reading(cal, rot))
    with pytest.raises(ValueError, match="lever"):
        zeroswatch.look_residual_deg(cal, ik, T, q, f, fresh=True)


def test_a_look_needs_three_reads_at_increasing_times():
    cal = _cal()
    rot = pose_rotation(*TILT)
    q, f = _tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), _reading(cal, rot))
    with pytest.raises(ValueError, match="at least 3"):
        zeroswatch.look_residual_deg(cal, ik, T[:2], q[:2], f[:2], fresh=True)
    with pytest.raises(ValueError, match="increasing"):
        zeroswatch.look_residual_deg(cal, ik, T[::-1], q, f, fresh=True)


class _NoClose:
    """A kinematics that closes no pose at any read."""

    def forward(self, q: np.ndarray, guess: np.ndarray) -> np.ndarray:
        raise ValueError("FK did not converge")


def test_reads_that_close_no_pose_are_inf_and_the_watch_calls_them_unclosed():
    cal = _cal()
    rot = pose_rotation(*TILT)
    q, f = _tile(ik.solve(pose_of(rot, [0.0, 0.0, Z])), _reading(cal, rot))
    r = zeroswatch.look_residual_deg(cal, _NoClose(), T, q, f, fresh=True)
    assert math.isinf(r)
    _, status = zeroswatch.step(zeroswatch.Watch(), r)
    assert status == zeroswatch.UNCLOSED
