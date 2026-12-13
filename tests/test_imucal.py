"""host/cal/imucal.py (#418): the plate IMU's stored calibration, its one writer, and the whole-turn resolver reading the IMU through it."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.base.refused import Refused
from host.cal import imucal
from host.cal.calstore import CalStore
from host.calrun import imuturn
from host.link.calmodel import TURN
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

POSE = np.array([3.0, -2.0, 0.0, 4.0, -3.0, 5.0])
# sweep6-1207's fit (felix ~/sp2-state/imu/sweep6-1207/deep.json): ~146 mg of z bias, the mount ~2° off the CAD's, the base 0.85° off level
BIAS = np.array([0.031, 0.0, 0.146])
GAIN = np.array([1.002, 0.989, 1.019])
LEVEL = np.radians([0.17, -0.85])


def report(A) -> dict:
    """An identification report's fields (host/cal/imureport.py summary) that the section takes."""
    return {
        "gyro": {"A": np.asarray(A).tolist(), "joint": {"k": [0.97, 1.02, 1.01], "bias_dps": [5.1, 1.2, -1.6], "tau_ms": 10.5, "rms_dps": 1.02}},
        "static": {"k": GAIN.tolist(), "bias_g": BIAS.tolist(), "level_deg": np.degrees(LEVEL).tolist(), "tilt_vs_encoders_deg": [0.05, 0.15]},
        "lever": {"r_mm": [120.0, -40.0, -20.0]},
    }


@pytest.fixture(scope="module")
def setup():
    rig = fresh_rig()
    ik = CrankIK(rig)
    A = IM.sensor_axes(rig) @ Rotation.from_rotvec(np.radians([0.7, -1.7, 0.4])).as_matrix()
    cal = imucal.of({"imu": imucal.section(report(A), "test", "now"), "rev": 7}, rig)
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


def test_section_needs_the_static_fit():
    with pytest.raises(ValueError, match="static fit"):
        imucal.section({"gyro": report(np.eye(3))["gyro"]}, "x", "now")


def test_one_writer(tmp_path):
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update("bringup:test", "seed", lambda d: d.update({"version": 1}), create=True)
    store.update(imucal.ACTOR, "sweep", lambda d: d.update({imucal.KEY: imucal.section(report(np.eye(3)), "sweep", "now")}))
    assert store.read()["imu"]["source"] == "sweep" and store.read()["imu"]["accel"]["bias_g"] == BIAS.tolist()
    with pytest.raises(ValueError, match="may not change"):
        store.update("host:trim", "x", lambda d: d["imu"].update({"source": "other"}))


def test_the_bias_refused_without_the_calibration_resolved_with_it(setup):
    """#418's floor: read as the CAD's frame with no bias, the 146 mg z bias puts gravity degrees off and every choice is refused; through the
    stored calibration a leg a turn off is put back."""
    rig, ik, cal, q, raw = setup
    off = q.copy()
    off[2] += TURN
    naive = raw / np.linalg.norm(raw)
    with pytest.raises(Refused, match="no whole turns fit alone"):
        imuturn.choose(ik, off, [2], IM.sensor_axes(rig), naive)
    f = cal.specific_force(raw)
    out, table = imuturn.choose(ik, off, [2], cal, f / np.linalg.norm(f))
    assert np.allclose(out, q) and table[0][0] < 0.01 and table[1][0] >= imuturn.APART_DEG


def test_mean_gravity_removes_bias_and_gain(setup):
    _, _, cal, _, raw = setup
    counts = np.round(raw * 8192).astype(int)  # ±4 g: 8192 counts a g
    line = f"imu {counts[0]} {counts[1]} {counts[2]} 0 0 0 0 1234567"
    g = imuturn.mean_gravity([line] * imuturn.MIN_SAMPLES, cal)
    want = cal.specific_force(counts / 8192)
    assert np.allclose(g, want / np.linalg.norm(want))
