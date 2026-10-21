"""rl/oracle.py against the cases with a closed form."""

import numpy as np

from rl.oracle import DT, G, Authority, Ball, causal, grid, solve

FAST = Authority(cap=10.0, W=1e4, Wdot=1e7, P=0.0, V=0.0, A=0.0)  # tilt at once, no translation
GRIP = Ball(mu=10.0)  # no slip limit


def test_still_ball_keeps_the_whole_radius():
    z = np.zeros((100, 3))
    assert abs(solve(z, z, [0, 0], [0, 0], FAST, GRIP)["m"] - 140.0) < 1e-6


def test_impulse_stops_in_v2_over_2a():
    """A kick at t = 0: the best is full tilt against it at once, stopping in v²/(2a), a = g·sin(cap)/(1 + k);
    on the grid the tilt starts within the kick's step (a lag of ≤ DT/2: ≤ v·DT/2 of travel)."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    v = 500.0
    k[0, 0] = v
    a = G * np.sin(np.radians(10.0)) / 1.4
    m = solve(z, k, [0, 0], [0, 0], FAST, GRIP)["m"]
    assert 140 - v * v / (2 * a) - v * DT <= m <= 140 - v * v / (2 * a) + 1.0


def test_foreknowledge_prepositions():
    """The oracle knows the kick is coming: it moves the ball upstream first, beating the reactive v²/(2a)."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[50, 0] = 500.0
    a = G * np.sin(np.radians(10.0)) / 1.4
    assert solve(z, k, [0, 0], [0, 0], FAST, GRIP)["m"] > 140 - 500.0 ** 2 / (2 * a) + 20


def test_steady_push_beyond_the_tilt_is_infeasible():
    """A constant push larger than the tilt's g·sin(cap)/(1 + k) cannot be held without translation authority."""
    z = np.zeros((200, 3))
    acc = z.copy()
    acc[:, 0] = 1.2 * G * np.sin(np.radians(10.0)) / 1.4
    assert solve(acc, z, [0, 0], [0, 0], FAST, GRIP)["m"] < 0


def test_grid_averages_and_sums():
    acc, kick = np.arange(64 * 3, dtype=float).reshape(64, 3), np.ones((64, 3))
    a, k = grid(acc, kick, rate=800.0)
    assert a.shape == (4, 3) and np.allclose(a[0], acc[:16].mean(0)) and np.allclose(k, 16)


def test_causal_oracle_cannot_preposition():
    """Event-causal: the same kick at 1 s is met only when it lands, so the margin is the reactive v²/(2a) again."""
    z, k = np.zeros((150, 3)), np.zeros((150, 3))
    k[50, 0] = 500.0
    a = G * np.sin(np.radians(10.0)) / 1.4
    m = causal(z, z, k, [0, 0], [0, 0], FAST, GRIP)["m"]
    assert 140 - 500.0 ** 2 / (2 * a) - 500.0 * DT <= m <= 140 - 500.0 ** 2 / (2 * a) + 1.0
