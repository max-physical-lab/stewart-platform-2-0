"""balance/kfkernel.py and estimator.ball_accel against the numpy they replaced (BallKF._step_py, pose_rotation's
transpose times −g): bit for bit where a kernel follows Accelerate's sums (source/platform.py
mirrors_accelerate), elsewhere within a few ulp of each entry's scale. Steps from the first frame's diagonal P
(zeros: their signs too) and from covariances any run reaches; poses at and about level."""

import numpy as np

from balance.estimator import G_MM, BallKF, KFSpec, ball_accel
from balance.kin import pose_rotation
from source.platform import mirrors_accelerate

ULP = 0 if mirrors_accelerate() else 8


def _same(got, ref, scale):
    assert got.dtype == ref.dtype and got.shape == ref.shape
    if ULP == 0:
        assert got.tobytes() == ref.tobytes()
    else:
        assert np.all(np.abs(got - ref) <= ULP * np.finfo(float).eps * scale)


def test_the_step_is_numpys():
    rng, kf = np.random.default_rng(11), BallKF(0.4, KFSpec())
    s = kf.spec
    for n in range(20000):
        dt = rng.choice([1.25e-3, rng.uniform(1e-5, 2e-2)])
        x = rng.normal(size=(2, 3)) * [100, 500, 50]
        if n % 5 == 0:
            P = np.diag([s.meas_mm ** 2, s.v0 ** 2, s.b0 ** 2])
        else:
            L = rng.normal(size=(3, 3)) * rng.uniform(0.1, 300, 3)
            P = L @ L.T
        a = rng.normal(size=2) * 300
        (xg, Pg), (xr, Pr) = kf._step(x, P, a, dt), kf._step_py(x, P, a, dt)
        _same(xg, xr, np.abs(xr).max())
        _same(Pg, Pr, np.abs(Pr).max())


def test_ball_accel_is_numpys():
    rng = np.random.default_rng(12)
    for n in range(20000):
        pose = np.zeros(6) if n % 7 == 0 else np.r_[np.zeros(3), rng.uniform(-15, 15, 3) * (n % 3 != 0)]
        k = 0.4 if n % 2 else 2 / 3
        ref = (pose_rotation(*pose[3:]).T @ np.array([0.0, 0, -G_MM]))[:2] / (1 + k)
        _same(ball_accel(pose, k), ref, G_MM)
