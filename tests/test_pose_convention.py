"""The pose convention R = Rz(yaw)·Ry(pitch)·Rx(roll) (kin/crank.py) against the space package: the forward (kin's pose_rotation
against space/legkin.py's pose_T, the numba ikpose kernel) and the inverse (kin's euler_of on the space forward, and the pose_of round
trip), on random poses inside the crank workspace. Both packages build R through the one kernel (kin/crankkernel.py rpy_matrix);
this test keeps them meeting, and the one inverse (euler_rpy) is checked against the forward it inverts."""

import numpy as np
import pytest

from core.rig import rig_of
from kin.crank import CrankIK, euler_of, pose_of, pose_rotation
from space.legkin import pose_T
from space.scene import ASSETS


@pytest.fixture(scope="module")
def workspace():
    """Random poses (x y z mm, roll pitch yaw deg) that every leg can reach, with the rig's platform center."""
    rig = rig_of(ASSETS)
    ik, rng = CrankIK(rig), np.random.default_rng(56)
    poses = []
    while len(poses) < 300:
        p = np.r_[rng.uniform(-15, 15, 3), rng.uniform(-10, 10, 3)]
        if ik.reach(p)[1].all():
            poses.append(p)
    return np.array(poses), np.asarray(rig["platform"]["center"], float)


def test_forward_kin_and_space_agree(workspace):
    poses, center = workspace
    R_space, _ = pose_T(poses, center)
    R_kin = np.array([pose_rotation(*p[3:]) for p in poses])
    np.testing.assert_allclose(R_kin, R_space, rtol=0, atol=1e-14)


def test_inverse_recovers_the_angles_of_the_space_forward(workspace):
    poses, center = workspace
    R_space, _ = pose_T(poses, center)
    np.testing.assert_allclose(euler_of(R_space), poses[:, 3:], rtol=0, atol=1e-9)


def test_pose_of_inverts_the_kin_forward(workspace):
    poses, _ = workspace
    back = np.array([pose_of(pose_rotation(*p[3:]), p[:3]) for p in poses])
    np.testing.assert_allclose(back, poses, rtol=0, atol=1e-9)
