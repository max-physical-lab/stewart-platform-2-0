"""core/gaussnewton.py: the fit, its early stop, and what `on_step` is told."""

import numpy as np
import pytest

from core.gaussnewton import gauss_newton

T = np.linspace(0, 2, 20)


def curve(x):
    return x[0] * np.exp(-x[1] * T)


def test_the_fit_is_found_and_the_loop_stops_once_no_entry_moves():
    rs = []
    x, J = gauss_newton(
        curve, curve([2.0, 0.7]), [1.5, 0.5], [1e-5, 1e-5], 50, on_step=lambda k, r: rs.append((k, np.linalg.norm(r)))
    )
    assert np.allclose(x, [2.0, 0.7], atol=1e-6) and J.shape == (20, 2)
    assert [k for k, _ in rs] == list(range(len(rs))) and len(rs) < 10
    assert rs[0][1] > 1e-2 > rs[-1][1]  # the residual each iteration started from


def test_tol_0_runs_every_iteration_and_the_start_is_not_changed():
    x0, n = np.array([1.5, 0.5]), []
    gauss_newton(curve, curve([2.0, 0.7]), x0, [1e-5, 1e-5], 12, tol=0.0, on_step=lambda k, _: n.append(k))
    assert len(n) == 12 and x0.tolist() == [1.5, 0.5]


def test_no_iterations_is_refused():
    with pytest.raises(ValueError, match="0 iterations"):
        gauss_newton(curve, 0.0, [1.0, 1.0], [1e-5, 1e-5], 0)
