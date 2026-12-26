"""control/kfkernel.py's steps against the equations they stand for (differences of the step itself, F P Fᵀ + Q in numpy), its numbers pinned on every
platform (it calls no libm: one shared golden, tests/kernel_inputs.py), and estimator.ball_accel against pose_rotation's transpose times −g."""

from dataclasses import asdict

import numpy as np
import pytest

from control import kfkernel
from control.estimator import KFSpec, ball_accel
from core.units import G_MM
from kin.crank import pose_rotation
from source.float_env import mirrors_accelerate
from tests.kernel_inputs import KF, Mix, _Kf, kf_frames, kf_state, kf_step

S = _Kf(**KF)
LONG = 0.12  # s, a stalled tick


def test_the_golden_inputs_are_the_filters_defaults():
    """tests/kernel_inputs.py writes KFSpec's numbers out (it must not build a filter); a changed default moves them here, loudly.
    radius_mm is no spec number (whoever makes a BallKF says it): the inputs carry the one they are run with."""
    assert KF == {**asdict(KFSpec()), "radius_mm": S.radius_mm}


@pytest.mark.parametrize("dt", [1 / 800, 0.03])
def test_the_slopes_are_those_of_the_step(dt):
    """By central differences, heavy side and all."""
    m = Mix(3)
    for n in range(200):
        x, _ = kf_state(m)
        if n % 4 == 0:
            x[2:4] = 0.0
        a, D = (m.span(-1500, 1500), m.span(-1500, 1500)), np.zeros((kfkernel.N, kfkernel.N))
        for j in range(kfkernel.N):
            h = 1e-5 * max(1.0, abs(x[j]))
            up, down = x.copy(), x.copy()
            up[j] += h
            down[j] -= h
            kfkernel.ahead(up, *a, dt, S)
            kfkernel.ahead(down, *a, dt, S)
            D[:, j] = (up - down) / (2 * h)
        F = kfkernel.slopes(x, *a, dt, S)
        assert np.allclose(F, D, rtol=1e-5, atol=1e-5), np.abs(F - D).max()


def test_a_step_carries_the_covariance_and_only_ever_adds_to_it():
    m = Mix(4)
    for _ in range(200):
        x, P = kf_state(m)
        a, dt = (m.span(-1500, 1500), m.span(-1500, 1500)), m.span(1e-4, LONG)
        F = kfkernel.slopes(x, *a, dt, S)
        before, angle = np.linalg.norm(x[13:]), np.linalg.norm(x[2:4]) * dt / S.radius_mm
        got = P.copy()
        kfkernel.step(x, got, *a, dt, S)
        size = np.sqrt(np.diag(got))
        Q = (got - F @ P @ F.T) / np.outer(size, size)
        assert np.allclose(Q, Q.T, atol=1e-10) and np.linalg.eigvalsh(Q)[0] > -1e-9
        assert (got - F @ P @ F.T)[2, 2] == pytest.approx(S.accel**2 * dt, rel=1e-3)
        added = got - F @ P @ F.T
        kept = np.linalg.norm(x[13:]) / before
        if angle < kfkernel.TURN:
            assert kept == pytest.approx(np.exp(-angle / kfkernel.HEAVY_RAD), abs=1e-14)
        assert added[15, 15] == pytest.approx((1 - kept**2) * S.heavy**2, abs=1e-7)
        assert np.allclose(added[4:6, 13:], added[13:15, 13:], atol=1e-7)
        assert np.allclose(added[13:, 13:], np.eye(3) * added[15, 15], atol=1e-7)


@pytest.mark.parametrize("speed", [5.0, 200.0, 2000.0])
@pytest.mark.parametrize("dt", [1 / 800, 0.01, LONG])
def test_what_is_not_known_of_the_pull_stays_what_an_uneven_ball_can_have(speed, dt):
    """Far from where it was last known, however long the steps: a ball that rolls at a known speed."""
    x, P = np.zeros(kfkernel.N), np.zeros((kfkernel.N, kfkernel.N))
    x[4:6] = 300.0
    for _ in range(round(max(100.0 / (speed * dt), 20))):
        x[2], x[3], x[8] = speed, 0.0, 0.0
        P[:4], P[:, :4] = 0.0, 0.0
        kfkernel.step(x, P, 0.0, 0.0, dt, S)
    assert np.abs(x[4:6]).max() < 1.0
    off_level = P[[4, 5], [4, 5]] + P[[6, 7], [6, 7]] - 2 * P[[4, 5], [6, 7]]
    assert np.sqrt(off_level) == pytest.approx([S.uneven, S.uneven], rel=0.05)
    place = np.eye(kfkernel.N)[4:6] - np.eye(kfkernel.N)[6:8] - np.eye(kfkernel.N)[13:15]
    assert np.sqrt(np.diag(place @ P @ place.T)) == pytest.approx([S.uneven, S.uneven], rel=0.05)


def test_the_step_is_pinned_on_every_platform(golden):
    golden("kf_step", kf_step(), shared=True)


def test_the_frames_are_pinned_on_every_platform(golden):
    got = kf_frames()
    assert 0.2 < got["lay"] / (got["n"] * 200) < 0.8  # (both kinds of ball are in the record)
    golden("kf_frames", got, shared=True)


def test_ball_accel_is_numpys():
    """Bit for bit where numpy sums as Accelerate does; elsewhere within 8 ulp of g."""
    rng = np.random.default_rng(12)
    for n in range(20000):
        pose = np.zeros(6) if n % 7 == 0 else np.r_[np.zeros(3), rng.uniform(-15, 15, 3) * (n % 3 != 0)]
        k = 0.4 if n % 2 else 2 / 3
        ref, got = (pose_rotation(*pose[3:]).T @ np.array([0.0, 0, -G_MM]))[:2] / (1 + k), ball_accel(pose, k)
        if mirrors_accelerate():
            assert got.tobytes() == ref.tobytes()
        else:
            assert np.all(np.abs(got - ref) <= 8 * np.finfo(float).eps * G_MM)
