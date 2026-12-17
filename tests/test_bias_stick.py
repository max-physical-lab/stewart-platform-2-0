"""control/kfkernel.py's stiction gate on the bias walk (KFSpec.bias_stick, #967): a ball slower than bias_stick does not let its bias
drift in proportion to its speed; faster, or with the gate off (0), the walk is bias_walk as before (the goldens pin those bits)."""

import numpy as np
import pytest

from control import kfkernel

A2 = 30.0**2
BW2 = 500.0**2
DT = 0.01
P0 = np.diag([0.25, 2.5e5, 9.0e4])


def _step(v, vs):
    x = np.zeros((2, 3))
    x[:, 1] = v  # both axes at velocity v (mm/s)
    xo, Po = np.empty((2, 3)), np.empty((3, 3))
    kfkernel.step(x, P0, np.zeros(2), DT, A2, BW2, vs, xo, Po)
    return Po


def _bias_walk(v, vs):
    """The variance the bias gained over one step (P[2,2] after minus before)."""
    return _step(v, vs)[2, 2] - P0[2, 2]


def test_gate_off_is_the_plain_walk():
    assert _bias_walk(0.0, 0.0) == pytest.approx(BW2 * DT, rel=1e-12)
    assert _bias_walk(50.0, 0.0) == pytest.approx(BW2 * DT, rel=1e-12)


def test_at_rest_the_bias_does_not_walk():
    assert _bias_walk(0.0, 5.0) == pytest.approx(0.0, abs=1e-9)


def test_fast_ball_walks_as_before():
    assert _bias_walk(20.0, 5.0) == pytest.approx(BW2 * DT, rel=1e-12)


def test_gate_is_linear_in_speed_below_the_scale():
    # speed per axis 2.5 on both: the norm is 2.5·√2 ≈ 3.54 mm/s, so the gate is 3.54/5
    v = 2.5
    gate = np.hypot(v, v) / 5.0
    assert _bias_walk(v, 5.0) == pytest.approx(gate * BW2 * DT, rel=1e-12)


def test_replay_matches_chained_steps_with_the_gate():
    ts = np.array([0.0, 0.01, 0.02, 0.02, 0.05])
    A = np.array([[1.0, -2.0], [0.0, 0.0], [3.0, 3.0], [0.5, 0.0]])
    vs = 4.0
    X = np.zeros((len(ts), 2, 3))
    PP = np.zeros((len(ts), 3, 3))
    X[0] = [[0.1, 0.0, 0.0], [0.0, 0.0, 0.0]]
    PP[0] = P0
    kfkernel.replay(ts, A, A2, BW2, vs, X, PP)
    x, P = X[0].copy(), P0.copy()
    for j in range(len(A)):
        if ts[j + 1] > ts[j]:
            xo, Po = np.empty((2, 3)), np.empty((3, 3))
            kfkernel.step(x, P, A[j], ts[j + 1] - ts[j], A2, BW2, vs, xo, Po)
            x, P = xo, Po
        assert np.allclose(X[j + 1], x, rtol=1e-12, atol=1e-12)
        assert np.allclose(PP[j + 1], P, rtol=1e-12, atol=1e-12)
