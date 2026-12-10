"""The resident slip tripwire's pure parts (ident/slipimu.py, #487) on synthetic data and the host's own kinematics: the gyro innovation is zero on
the model; an injected slip integrates to the FK rotation it causes; the localisation finds the leg and the size of a noiseless step; the
windowed statistic fires on an injected 1° step inside its window and not on noise at the one-per-hour threshold."""

from __future__ import annotations

import numpy as np
import pytest

from core.rig import rig_of
from host.cal import geomstore as GS
from ident import slipimu as S


@pytest.fixture(scope="module")
def ik():
    return GS.ik({}, rig_of())  # no store: the CAD's geometry, no backlash (the host's IK on a fresh rig)


@pytest.fixture(scope="module")
def cal():
    """Stored-style calibration values: a mount turned 1.5°, gains and biases off the ideal, a lever arm and a level."""
    from scipy.spatial.transform import Rotation

    A = Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix()
    return S.Cal(
        A=A,
        kg=np.array([0.97, 1.02, 1.01]),
        bg=np.array([0.09, 0.02, -0.03]),
        tau=0.0105,
        ka=np.array([1.002, 0.989, 1.019]),
        ba=np.array([0.031, 0.0, 0.146]),
        level=np.array([0.003, -0.015]),
        r_mm=np.array([147.3, -90.6, 21.7]),
    )


def _q_path(n: int, amp: float = 0.12) -> np.ndarray:
    """Smooth crank paths (rad) that move the plate in all six pose directions."""
    t = np.arange(n) / S.FS
    f = np.array([0.31, 0.47, 0.23, 0.41, 0.37, 0.29])
    ph = np.array([0.0, 1.1, 2.0, 0.6, 2.7, 1.9])
    return amp * np.sin(2 * np.pi * f * t[:, None] + ph)


def test_window_sum_is_the_trailing_sum():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(300, 3))
    got = S.window_sum(x, 40)
    for i in (0, 17, 39, 40, 299):
        assert np.allclose(got[i], x[max(0, i - 39) : i + 1].sum(axis=0))


def test_perp_removes_the_reading_component():
    rng = np.random.default_rng(2)
    s = rng.normal(size=(50, 3)) + np.array([0.0, 0.0, 1.0])
    x = rng.normal(size=(50, 3))
    p = S.perp(x, s)
    assert np.allclose(np.einsum("ni,ni->n", p, s), 0.0, atol=1e-12)


def test_gyro_innovation_is_zero_on_the_model(ik, cal):
    """A rate the model generates (w = k ⊙ (Aᵀ ω(t − τ)) + b, from the chain of the encoders' cranks) leaves the innovation at zero."""
    n = 2000
    t = np.arange(n) / S.FS
    q = _q_path(n)
    mot = S.D.motion(t, S.chain(ik, q))
    w_true = mot.w  # plate-frame rate at the plate's time
    w_sensor = cal.kg * (w_true @ cal.A) + cal.bg  # (w_true @ A) = (Aᵀ ω) per row
    res = S.gyro_res(w_sensor, mot, S.Cal(cal.A, cal.kg, cal.bg, cal.tau, cal.ka, cal.ba, cal.level, cal.r_mm))
    assert np.max(np.abs(res)) < 1e-12


def test_slip_increment_integrates_to_the_fk_rotation(ik, cal):
    """A static crank slipped by S rad: the rate difference it makes, integrated over the ramp and after, is the rotation between the two
    steady poses (the gyro's view of the step)."""
    n = 600
    t = np.arange(n) / S.FS
    q0 = np.array([0.02, -0.03, 0.01, 0.0, 0.015, -0.02])
    q = np.tile(q0, (n, 1))
    g0 = ik.forward(q0, np.zeros(6))
    leg, size = 2, np.radians(4.5)
    dw, _ = S.slip_increment(ik, q, t, 100, leg, size, g0, cal)
    step = dw.sum(axis=0) / S.FS  # the ramp is inside the segment: ∫ Δω dt
    q_s = q0.copy()
    q_s[leg] += size
    pose_s = ik.forward(q_s, g0)
    want = S.rotvec_body(g0, pose_s)
    assert np.allclose(dw[:100], 0.0)  # nothing before the slip
    assert np.linalg.norm(step - want) < 0.02 * np.linalg.norm(want)


def test_localise_recovers_leg_and_size_of_a_noiseless_step(ik):
    q0 = np.array([0.05, -0.02, 0.03, 0.01, -0.04, 0.02])
    pose0 = ik.forward(q0, np.zeros(6))
    grid = np.radians(np.arange(-30.0, 30.0 + 1e-9, 0.05))
    hyp = S.hypotheses(ik, q0, pose0, grid)
    for leg, size_deg in ((2, 4.5), (4, -9.0), (0, 1.125)):
        q_s = q0.copy()
        q_s[leg] += np.radians(size_deg)
        theta = S.rotvec_body(pose0, ik.forward(q_s, pose0))
        got_leg, got_s, dist = S.localise(theta, hyp, grid)
        assert got_leg == leg
        assert abs(np.degrees(got_s) - size_deg) < 0.06
        assert dist < 1e-3


def test_the_windowed_statistic_fires_on_a_one_degree_step_and_not_on_noise():
    """White gyro noise (1e-3 rad/s per sample): a 1° rotation step about one axis is inside the W = 0.5 s window and crosses the one-per-hour
    threshold within it; the noise alone does not cross the same threshold over 60 s."""
    rng = np.random.default_rng(3)
    n = int(60 * S.FS)
    noise = rng.normal(0.0, 1e-3, size=(n, 3))
    win = int(0.5 * S.FS)
    sigma = (S.window_sum(noise, win) / S.FS).std(axis=0)
    thr = S.sigma_threshold(sigma, 0.5, per_hour=1.0)
    quiet = np.sqrt(S.mahal2(S.window_sum(noise, win) / S.FS, sigma))
    edges = np.count_nonzero((quiet[1:] > np.sqrt(thr)) & (quiet[:-1] <= np.sqrt(thr)))
    assert edges <= 2  # one per hour over 60 s: ~0.02 expected; a few would mean the threshold's rate is wrong
    j = 2000
    step_rad = np.radians(1.0)
    rate = np.zeros((n, 3))
    rate[j : j + 10, 0] = step_rad / (10 / S.FS)  # the 50 ms ramp of the rotation
    x = noise + rate
    stat = np.sqrt(S.mahal2(S.window_sum(x, win) / S.FS, sigma))
    hit = S.first_cross(stat, np.sqrt(thr), j, win)
    assert hit is not None and hit - j < win
