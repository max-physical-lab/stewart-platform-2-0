"""The rally host's online learners (host/wallearn.py): the camera's frame noise from the filter's innovations
(covariance matching) and the landing's bias hit to hit; the filter's Magnus model (host/wallkernel.py) against the
planner's flight (returning/nbfly.py)."""

import numpy as np

from balance.ball import BALLS
from catching.flight import drag_c, lift_c
from host import flightkernel, wallkernel
from host.flight import G_MM, SUB
from host.wallearn import Aim, Noise
from returning.nbfly import coeffs, track


def test_noise_recovers_the_cameras_pixel_and_diameter_noise_off_smooth_tracks():
    rng = np.random.default_rng(0)
    px, sd = 1.7, 2.8
    nz = Noise((0.6, 0.6))
    for arc in range(12):  # a ball coming down: the pixel's and the diameter's own smooth tracks under the noise
        t = np.arange(48) / 120
        u = 640 + 300 * t + 900 * t ** 2 + rng.normal(0, px, t.size)
        v = 480 - 200 * t + 400 * t ** 2 + rng.normal(0, px, t.size)
        d = 648 * 67 / (950 - 1500 * t - 2000 * t ** 2) + rng.normal(0, sd, t.size)
        for k in range(t.size):
            nz.frame(arc + t[k], (u[k], v[k]), d[k], arc if k != 20 else -1)  # (a bounce at 20: the stretch broken)
    assert abs(nz.px - px) < 0.1 * px and abs(nz.d_px - sd) < 0.12 * sd
    assert Noise((0.6, 0.9)).px == 0.6  # (too few samples: the prior)


def test_aim_learns_a_constant_landing_bias_and_gates_a_wild_one():
    rng = np.random.default_rng(1)
    a, b = Aim(), np.array([25.0, -12.0])
    for _ in range(60):
        a.take(b + rng.normal(0, 15.0, 2))
    assert np.hypot(*(a.b - b)) < 8.0
    n = a.n
    assert not a.take(a.b + [200.0, 0.0]) and a.n == n


def test_landing_carries_the_contact_down_its_incoming_velocity():
    assert np.allclose(Aim().landing([10.0, 0, 300.0], [500.0, 0, -5000.0], 250.0), [15.0, 0.0])


def test_the_filters_lift_is_the_planners_magnus():
    ball = BALLS["tennis"]
    w = np.array([0.0, 40.0, -15.0])
    x0 = np.array([0.0, 0.0, 900.0, 600.0, -300.0, -2500.0])
    prm = np.array([drag_c(ball) * 1e-3, 0.0, 33.5, 0.75, 60.0, 0.06, 80.0, 2.0, SUB, G_MM])
    x, P, xb, Pb = x0.copy(), np.zeros((6, 6)), np.empty(6), np.empty((6, 6))
    for _ in range(300):
        wallkernel.substep(x, P, SUB, prm, w, lift_c(ball), xb, Pb)
        x, xb, P, Pb = xb, x, Pb, P
    cd, cl = coeffs(ball)
    ref = track(x0[:3] * 1e-3, x0[3:] * 1e-3, w, cd, cl, SUB, 300)[-1] * 1e3
    assert np.abs(x - ref).max() < 1e-3
    x2, P2 = x0.copy(), np.zeros((6, 6))
    for _ in range(300):  # without spin: the plain kernel's bits
        flightkernel.substep(x2, P2, SUB, prm, xb, Pb)
        x2, xb, P2, Pb = xb, x2, Pb, P2
    x3, P3 = x0.copy(), np.zeros((6, 6))
    for _ in range(300):
        wallkernel.substep(x3, P3, SUB, prm, np.zeros(3), lift_c(ball), xb, Pb)
        x3, xb, P3, Pb = xb, x3, Pb, P3
    assert np.abs(x3 - x2).max() < 1e-9 and np.abs(x - x2).max() > 1.0
