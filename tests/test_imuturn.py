"""host/calrun/imuturn.py (#311): the plate IMU's gravity picks the whole turns of doubted legs, and refuses when no choice fits alone."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.base.refused import Refused
from host.calrun import imuturn
from host.link.calmodel import TURN
from host.sense import imumount as IM
from kin.crank import CrankIK
from tests.built import fresh_rig

POSE = np.array([3.0, -2.0, 0.0, 4.0, -3.0, 5.0])  # mm, deg (x y z roll pitch yaw): a plate at rest off home


@pytest.fixture(scope="module")
def setup():
    rig = fresh_rig()
    ik, axes = CrankIK(rig), IM.sensor_axes(rig)
    pose = POSE + np.array([0, 0, ik.forward(np.zeros(6), np.zeros(6))[2], 0, 0, 0])
    q = ik.solve(pose)
    R = Rotation.from_euler("ZYX", pose[[5, 4, 3]], degrees=True).as_matrix()
    f = axes.T @ (R.T @ imuturn.EZ)  # what the IMU reads at rest: the vertical in the sensor's frame
    return ik, axes, q, f


@pytest.mark.parametrize("leg,k", [(0, 1), (3, -1), (5, 1)])
def test_a_leg_a_turn_off_is_put_back(setup, leg, k):
    ik, axes, q, f = setup
    off = q.copy()
    off[leg] += k * TURN
    out, table = imuturn.choose(ik, off, [leg], axes, f)
    assert np.allclose(out, q) and table[0][0] < 0.01 and table[1][0] >= imuturn.APART_DEG


def test_two_doubted_legs(setup):
    ik, axes, q, f = setup
    off = q.copy()
    off[[1, 4]] += np.array([1, -1]) * TURN
    out, _ = imuturn.choose(ik, off, [1, 4], axes, f)
    assert np.allclose(out, q)


def test_a_gravity_no_choice_fits_is_refused(setup):
    ik, axes, q, _ = setup
    tilted = Rotation.from_euler("x", 20, degrees=True).as_matrix() @ axes.T @ imuturn.EZ
    with pytest.raises(Refused, match="no whole turns fit alone"):
        imuturn.choose(ik, q, [0], axes, tilted)


def test_mean_gravity_needs_samples():
    line = "imu 0 0 8192 0 0 0 0 1234567"  # ±4 g: 8192 counts a g
    g = imuturn.mean_gravity([line] * imuturn.MIN_SAMPLES + ["ok imu 100"])
    assert np.allclose(g, [0, 0, 1])
    with pytest.raises(Refused, match="IMU samples"):
        imuturn.mean_gravity([line] * (imuturn.MIN_SAMPLES - 1))


@pytest.mark.parametrize("per_read,reads,ok", [(30, 2, True), (10, 3, False)])
def test_gravity_reads_again_until_enough_samples(per_read, reads, ok):
    """REAL 12-07: one 1 s read in the probe (the drives on) gave 45 samples; reads are added up to WINDOWS until MIN_SAMPLES."""
    sent = []

    class Machine:
        def esp(self, text, wait=0.5):
            sent.append(text)
            if text != f"imu {imuturn.STREAM_HZ}":
                return {"lines": []}
            return {"lines": [{"text": "imu 0 0 8192 0 0 0 0 1234567"}] * per_read, "lost": 3}

    if ok:
        assert np.allclose(imuturn.gravity(Machine()), [0, 0, 1])
    else:
        with pytest.raises(Refused, match=r"30 IMU samples in 3 reads .*\(10, 3\)"):
            imuturn.gravity(Machine())
    assert sent.count(f"imu {imuturn.STREAM_HZ}") == reads and sent[-1] == "imu 0"
