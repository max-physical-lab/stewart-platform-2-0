"""host/calrun/slipsolve.py: the rest pose's tilt residual the IMU's checks read (pure: noise-free poses off the nominal rig)."""

import numpy as np
import pytest

from host.cal import imucal
from host.calrun import slipsolve as S
from kin.crank import CrankIK
from tests.built import fresh_rig


@pytest.fixture(scope="module")
def setup():
    ik = CrankIK(fresh_rig())
    return ik, imucal.ideal(fresh_rig())


def pose(ik, cal, q, off=0.0, leg=2):
    """The encoders' reads (the truth `q` less `off` deg on `leg`) and the gravity at the truth."""
    d = np.zeros(6)
    d[leg] = np.radians(off)
    return S.Obs(q - d, imucal.plate_vertical(ik, cal.up, q))


def test_reads_that_fit_gravity_have_no_residual(setup):
    ik, cal = setup
    assert S.tilt_rms(ik, cal, [pose(ik, cal, np.zeros(6))]) < 0.01


def test_a_leg_a_few_degrees_off_leaves_a_residual_past_the_floor(setup):
    ik, cal = setup
    assert S.tilt_rms(ik, cal, [pose(ik, cal, np.zeros(6), off=20.0)]) > S.CLEAN_DEG


def test_a_tilted_pose_is_weighed_by_its_tilt(setup):
    ik, cal = setup
    flat, tilted = pose(ik, cal, np.zeros(6)), pose(ik, cal, np.radians([10, 0, 0, 0, 0, 0]))
    assert flat.weight == pytest.approx(1.0, abs=0.05) and tilted.weight > flat.weight


def test_a_correction_on_the_slipped_leg_removes_the_residual(setup):
    ik, cal = setup
    o = pose(ik, cal, np.zeros(6), off=20.0)
    assert S.tilt_rms(ik, cal, [o], (2,), np.radians([20.0])) < 0.01
