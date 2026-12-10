"""host/cal/imuzero.py: the encoders' zero error and the base's level from the plate IMU alone, at rest (synthetic: a hidden z and level,
an IMU map with a cross-axis term the stored diagonal form lacks, the CAD kinematics). The recovery is read at the calibration's own test
poses (host/cal/calibrate.py TESTS' kind: the plate's pose the host would command, FK(IK(sp) + z) against the truth's), not only in z."""

import numpy as np
import pytest

from core.rot import rotvec
from host.cal import imuzero as IZ
from kin.crank import ZERO, CrankIK
from tests.built import fresh_rig

A = rotvec(np.radians([1.0, -1.5, 0.8])) @ np.array([[-0.03, -0.49, 0.87], [0.01, -0.87, -0.49], [0.999, -0.006, 0.034]])
K = np.array([1.002, 0.989, 1.019])
BA = np.array([0.031, 0.0, 0.146])  # g: the stored accelerometer's bias (host/cal/imucal.py)
CROSS = np.array([[0.0, 3e-3, 0.0], [-2e-3, 0.0, 0.0], [0.0, 0.0, 0.0]])  # g per unit: cross-axis terms the stored diagonal form lacks
M_TRUE = np.diag(K) @ A.T + CROSS
Z_TRUE = np.radians([0.6, -0.4, 0.8, -1.1, 0.5, -0.3])  # rad: a hidden zero error of about 1° a crank
LEVEL_TRUE = np.radians([0.17, -0.85])
TOL_Z_DEG = 0.2  # the recovery bound the z of a 0.3 mg IMU must meet
COARSE_POSE_MM = 1.0


def cal() -> IZ.IMUCal:
    return IZ.IMUCal(M_TRUE, BA)


def poses(ik: CrankIK, n: int = 24, seed: int = 3) -> list[np.ndarray]:
    """n feasible poses (mm, deg) in a box around home, drawn with a fixed seed (a pose the CrankIK cannot reach is redrawn)."""
    rng = np.random.default_rng(seed)
    out: list[np.ndarray] = []
    while len(out) < n:
        sp = np.array([*rng.uniform(-20, 20, 2), rng.uniform(10, 40), *rng.uniform(-8, 8, 2), rng.uniform(-10, 10)])
        try:
            ik.solve(sp, ZERO)
        except ValueError:
            continue
        out.append(sp)
    return out


def stills(ik: CrankIK, sps, z, level, noise_g: float, seed: int = 5) -> list[IZ.Still]:
    """What the IMU reads at each pose: the encoders at IK(sp) − z (the crank sits at q + z), the model's specific force, plus noise."""
    rng = np.random.default_rng(seed)
    out = []
    for sp in sps:
        q = ik.solve(sp, ZERO) - z  # the encoders read q, the crank is at q + z
        f = IZ.predict(ik, cal(), q, z, level, ik.forward(q + z, sp))
        out.append(IZ.Still(q, f + rng.normal(0, noise_g, 3)))
    return out


def pose_error_mm_deg(ik: CrankIK, sps, z_est, z_true=Z_TRUE) -> tuple[float, float]:
    """(max position error mm, max rpy error deg) of the plate commanded to each setpoint with the trim z_est (host/cal/homing.py
    `stands`): the crank sits at IK(sp) + z_true − z_est, so the error is FK(IK(sp) + z_true − z_est) − sp."""
    mm, dg = 0.0, 0.0
    for sp in sps:
        sp = np.asarray(sp, float)
        d = ik.forward(ik.solve(sp, ZERO) + z_true - z_est, sp) - sp
        mm, dg = max(mm, float(np.linalg.norm(d[:3]))), max(dg, float(np.abs(d[3:]).max()))
    return mm, dg


@pytest.fixture(scope="module")
def ik() -> CrankIK:
    return CrankIK(fresh_rig())


def test_exact_model_recovers_zero_and_level(ik):
    """No noise, the model exact: the solve returns the hidden z and level. The 1.7° prior still pulls the weakest mode by ~0.002° at
    0.1 mg (a weaker prior removes it: checked by hand), so the bound is 0.01°."""
    sps = poses(ik)
    sol = IZ.solve(ik, cal(), stills(ik, sps, Z_TRUE, LEVEL_TRUE, 0.0), sd_g=1e-4)
    assert np.degrees(np.abs(sol.z - Z_TRUE)).max() < 1e-2
    assert np.degrees(np.abs(sol.level - LEVEL_TRUE)).max() < 1e-2


def test_noise_limited_recovery_meets_the_coarse_pose(ik):
    """0.3 mg per still (the block means of imu-1205g: 0.3 mg at 0.25 s), 24 poses: z within TOL_Z_DEG, and the plate pose the host would
    command within the coarse bound (docs/bringup.md §0.1: 1.0 mm)."""
    sps = poses(ik)
    sol = IZ.solve(ik, cal(), stills(ik, sps, Z_TRUE, LEVEL_TRUE, 3e-4), sd_g=3e-4)
    assert np.degrees(np.sqrt(((sol.z - Z_TRUE) ** 2).mean())) < TOL_Z_DEG
    assert np.all(np.abs(sol.z - Z_TRUE) < 4 * sol.sd_z)  # the error is what the solve's own covariance says, to 4 sigma
    mm, _ = pose_error_mm_deg(ik, sps[:8], sol.z)
    assert mm < COARSE_POSE_MM


def test_broken_fk_fails_the_recovery(ik):
    """Deliberately wrong kinematics (leg 0's lower joint 2 mm off the CAD): the same data, solved through that FK, must miss the recovery
    bound. If it still passed, the recovery test above could not tell a wrong model from a right one."""
    rig = fresh_rig()
    rig["legs"][0]["lower"] = list(np.asarray(rig["legs"][0]["lower"], float) + np.array([2.0, 0.0, 0.0]))
    broken = CrankIK(rig)
    sps = poses(ik)
    st = stills(ik, sps, Z_TRUE, LEVEL_TRUE, 3e-4)
    sol = IZ.solve(broken, cal(), st, sd_g=3e-4)
    assert np.degrees(np.sqrt(((sol.z - Z_TRUE) ** 2).mean())) > TOL_Z_DEG


def test_fit_imu_recovers_the_general_map_and_bias_with_z_held(ik):
    """The other use: with z known (the camera's), the general map M, the bias and the level refit from the same stills. The start is the
    stored diagonal form (no cross-axis terms), so the cross terms must come from the data. The vertical axis sees gain and bias nearly as
    one parameter (host/sense/imu.py), so their bound is the same 1e-3 but the fit needs the tilted stills to separate them."""
    sps = poses(ik)
    st = stills(ik, sps, Z_TRUE, LEVEL_TRUE, 0.0)
    start = IZ.IMUCal(np.diag(K) @ A.T, BA + 0.005)  # the stored diagonal, a little off in bias
    c, lev, cov = IZ.fit_imu(ik, start, st, Z_TRUE, sd_g=1e-4)
    assert np.degrees(np.abs(lev - LEVEL_TRUE)).max() < 1e-2
    assert np.abs(c.M - M_TRUE).max() < 1e-3
    assert np.abs(c.ba - BA).max() < 1e-3
    assert cov.shape == (14, 14)


def test_no_stills_refused(ik):
    with pytest.raises(ValueError):
        IZ.solve(ik, cal(), [], sd_g=1e-3)


def test_tilt_between_identical_zeros_is_zero(ik):
    sp = poses(ik, 1)[0]
    q = ik.solve(sp, ZERO)
    assert IZ.tilt_deg(ik, q, Z_TRUE, q, Z_TRUE) < 1e-6
    assert IZ.tilt_deg(ik, q, Z_TRUE, q, np.zeros(6)) > 0.0
