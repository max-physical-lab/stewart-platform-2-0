"""host/cal/imucal.py (#418): the plate IMU's stored calibration, its one writer, and the rest reader taking the IMU through it."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.cal import imucal
from host.cal.calstore import CalStore
from host.calrun import imuturn
from host.calrun.imuwindow import MIN_SAMPLES
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

POSE = np.array([3.0, -2.0, 0.0, 4.0, -3.0, 5.0])
# sweep6-1207's fit (felix ~/sp2-state/imu/sweep6-1207/deep.json): ~146 mg of z bias, the mount ~2° off the CAD's, the base 0.85° off level
BIAS = np.array([0.031, 0.0, 0.146])
GAIN = np.array([1.002, 0.989, 1.019])
LEVEL = np.radians([0.17, -0.85])


def stored(A, source: str = "test") -> dict:
    """The `imu` section as the store holds it (host/cal/imucal.py section_of_identity writes it)."""
    return {
        "A": np.asarray(A).tolist(),
        "gyro": {"k": [0.97, 1.02, 1.01], "bias_rad_s": np.radians([5.1, 1.2, -1.6]).tolist(), "tau_s": 0.0105},
        "accel": {"k": GAIN.tolist(), "bias_g": BIAS.tolist()},
        "level_rad": LEVEL.tolist(),
        "r_mm": [120.0, -40.0, -20.0],
        "source": source,
        "at": "now",
        "rms": {"tilt_deg": 0.11, "gyro_dps": 1.02},
    }


@pytest.fixture(scope="module")
def setup():
    rig = fresh_rig()
    ik = CrankIK(rig)
    A = IM.sensor_axes(rig) @ Rotation.from_rotvec(np.radians([0.7, -1.7, 0.4])).as_matrix()
    cal = imucal.of({"imu": stored(A), "rev": 7}, rig)
    pose = POSE + np.array([0, 0, ik.forward(np.zeros(6), np.zeros(6))[2], 0, 0, 0])
    q = ik.solve(pose)
    R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()
    raw = GAIN * (A.T @ (R.T @ cal.up)) + BIAS  # what the accelerometer reads at rest (g)
    return rig, ik, cal, q, raw


def test_section_round_trip(setup):
    rig, _, cal, _, _ = setup
    assert cal.rev == 7 and np.allclose(cal.ba, BIAS) and np.allclose(cal.ka, GAIN) and np.allclose(cal.level, LEVEL)
    assert np.isclose(np.degrees(np.arccos(cal.up @ imucal.EZ)), np.hypot(0.17, 0.85), atol=1e-6)
    ideal = imucal.of({}, rig)
    assert ideal.rev is None and np.allclose(ideal.A, IM.sensor_axes(rig)) and np.allclose(ideal.up, imucal.EZ)


def test_section_without_gyro_gain_reads_unknown_not_unit():
    sec = stored(np.eye(3))
    del sec["gyro"]["k"]
    cal = imucal.of({"imu": sec, "rev": 7})
    assert cal.kg is None  # (unknown, never a guessed unit gain, #1677)
    assert imucal.of({}).kg is None
    from host.served import realsense

    assert realsense.reading(np.array([0.0, 0.0, 1.0]), np.array([0.1, 0.0, 0.0]), 25.0, cal)["gyro_dps"] is None


def test_one_writer(tmp_path):
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update("bringup:test", "seed", lambda d: d.update({"version": 1}), create=True)
    store.update(imucal.ACTOR, "sweep", lambda d: d.update({imucal.KEY: stored(np.eye(3), "sweep")}))
    assert store.read()["imu"]["source"] == "sweep" and store.read()["imu"]["accel"]["bias_g"] == BIAS.tolist()
    with pytest.raises(ValueError, match="may not change"):
        store.update("host:trim", "x", lambda d: d["imu"].update({"source": "other"}))


def test_mean_gravity_removes_bias_and_gain(setup):
    _, _, cal, _, raw = setup
    counts = np.round(raw * 8192).astype(int)  # ±4 g: 8192 counts a g
    line = f"imu {counts[0]} {counts[1]} {counts[2]} 0 0 0 0 1234567"
    g = imuturn.mean_gravity([line] * MIN_SAMPLES, cal)
    want = cal.specific_force(counts / 8192)
    assert np.allclose(g, want / np.linalg.norm(want))


def test_the_attitude_closes_at_the_park_pose_where_newton_from_pose_0_does_not(setup):
    """The IMU checks' route from the reads to an attitude (slipsolve.tilt_rms: the rest tilt, the slip guard) at the park pose (z 135): Newton
    from pose 0 alone does not converge there, so every check read `unclosed` while the machine sat parked (REAL, 12-14)."""
    from host.base.rigdata import PARK_POSE

    _, ik, _, _, _ = setup
    pose = np.array([*PARK_POSE[:3], 1.0, -0.5, 2.0])
    q = ik.solve(pose)
    with pytest.raises(ValueError):
        ik.forward(q, np.zeros(6))  # (the premise)
    R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()
    assert np.abs(imucal.attitude(ik, q) - R).max() < 1e-9
