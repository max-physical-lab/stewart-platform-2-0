"""returning/restitution.py: κ from the frames of a contact, its gates, and the update's bookkeeping."""

import numpy as np
import pytest

from balance.ball import BALLS
from returning.restitution import BIAS, K_RANGE, PRIOR, Q, Restitution
from returning.strike import law as law_of

LAW = law_of(BALLS["golf"])
N = np.array([np.sin(0.1), 0.0, np.cos(0.1)])
G = np.array([0.0, 0.0, -9810.0])


def frames(kappa, u=0.0, v_in=(400.0, 100.0, -3000.0), seed=1, bounce=True, shift=0.0):
    """Synthetic 120 fps frames of a ball meeting the plate (normal N, speed u along it) at t = 0."""
    v_in = np.asarray(v_in, float)
    rel = (v_in - u * N) @ N
    v_out = v_in - (1 + kappa * float(LAW.e(-rel * 1e-3))) * rel * N if bounce else v_in
    t = np.arange(-0.1, 0.1, 1 / 120) + 0.003
    z = np.where(t[:, None] < 0, v_in * t[:, None], v_out * t[:, None] + shift) + 0.5 * G * t[:, None] ** 2
    R = np.tile(np.diag([0.3, 0.3, 3.0]) ** 2, (len(t), 1, 1))
    z = z + np.random.default_rng(seed).normal(0, 1, z.shape) * np.sqrt(np.diagonal(R, 0, 1, 2))
    return t, z, R


def plate(u=0.0, kind="strike"):
    return lambda _t: (N, u, kind)


@pytest.mark.parametrize("kappa,u", [(0.95, 0.0), (1.04, 800.0)])
def test_reads_a_contact(kappa, u):
    k = Restitution(LAW)
    m = k.measure(*frames(kappa, u), 0.004, plate(u))
    assert m is not None and abs(m["t"]) < 3e-3
    assert abs(m["kappa"] - kappa) < 3 * m["sd"] and m["sd"] < 0.03
    assert k.update(m) and abs(k.law().e(2.0) / LAW.e(2.0) - k.mean) < 1e-12


def test_the_plates_speed_error_is_in_the_variance():
    """σ_u 20 mm/s on a 3 m/s approach: dκ/κ ≈ δu(1 + 1/e)/v_n ≈ 1.5 %, more than the fits' own."""
    m = Restitution(LAW).measure(*frames(1.0, 800.0), 0.004, plate(800.0))
    assert m is not None and m["sd"] > 0.012


@pytest.mark.parametrize("case,why", [
    ({"bounce": False}, "out"),  # no contact: the ball goes on through (a bounce the filter made up)
    ({"v_in": (400.0, 100.0, -300.0)}, "vn"),  # too slow to read
    ({"shift": 20.0}, "gap"),  # the arcs do not meet (a double contact, a rim)
    ({"kappa": 0.5}, "range"),  # a dead bounce: a rim hit
])
def test_refuses(case, why):
    k = Restitution(LAW)
    kw = {"kappa": 1.0, **case}
    assert k.observe(*frames(**kw), 0.004, plate()) is None
    assert k.rejected == {why: 1} and k.n == 0 and k.mean == 1.0


def test_the_gate_keeps_an_outlier_out():
    k = Restitution(LAW)
    for s in range(6):
        assert k.observe(*frames(0.96, seed=s), 0.004, plate()) is not None
    m = k.measure(*frames(1.2, seed=9), 0.004, plate())
    assert m is not None and K_RANGE[0] <= m["kappa"] <= K_RANGE[1]
    assert not k.update(m) and k.rejected["gate"] == 1 and abs(k.mean - 0.96) < 0.01


def test_sequential_updates_do_not_average_the_bias_away():
    k = Restitution(LAW)
    for s in range(30):
        k.observe(*frames(0.96, seed=s), 0.004, plate())
    floor = 1 / np.sqrt(1 / PRIOR ** 2 + 1 / BIAS["strike"] ** 2)
    assert k.n == 30 and abs(k.mean - 0.96) < 0.006 and floor <= k.sd < floor * 1.2
    sd = k.sd
    k.new_throw()
    assert k.sd > sd and abs(k.mean - 0.96) < 0.006  # process noise widens, does not move
    k.reset()
    assert (k.mean, k.sd, k.n) == (1.0, PRIOR, 0)
    assert Q > 0


def test_passive_bounces_weigh_less():
    s, p = Restitution(LAW), Restitution(LAW)
    for i in range(5):
        s.observe(*frames(0.96, seed=i), 0.004, plate(kind="strike"))
        p.observe(*frames(0.96, seed=i), 0.004, plate(kind="passive"))
    assert p.sd > s.sd and abs(p.mean - 1) < abs(s.mean - 1)
