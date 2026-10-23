"""rl/impacts.py: the 3-D Routh–Coulomb law is catching/impact.py's `mirror` in the plane, and `metrics` reads it back."""

import numpy as np
import pytest

from balance.ball import BALLS
from catching.impact import mirror
from rl.impacts import routh, routh_metrics


@pytest.mark.parametrize("ball", ["golf", "pingpong"])
@pytest.mark.parametrize("vh, vz, theta", [(0.0, 2.4, 0.0), (0.5, 1.0, 0.07), (1.0, 4.4, 0.14), (3.0, 0.5, 0.0)])
def test_routh_is_mirror_in_the_plane(ball, vh, vz, theta):
    b = BALLS[ball]
    ox, oz, spin_r, _, _ = mirror(vh, vz, theta, 0.0, b.restitution, b.mu, b.k)
    n, t = np.array([-np.sin(theta), np.cos(theta)]), np.array([np.cos(theta), np.sin(theta)])
    v = np.array([vh, -vz])
    v_out, w_out = routh([v @ t, 0.0, v @ n], [0.0, 0.0, 0.0], ball, ex=0.0)
    world = v_out[0] * t + v_out[2] * n
    assert world == pytest.approx([float(ox), float(oz)], abs=1e-12)
    assert w_out[1] * b.radius == pytest.approx(float(spin_r), abs=1e-12)  # ω_y·r: rolling along +t when > 0


def test_metrics_reads_the_law():
    m = routh_metrics([1.0, 0.0, -2.4], [0.0, 0.0, 0.0], "golf", ex=0.0)
    assert m["e"] == pytest.approx(0.8)
    assert m["removal"] == pytest.approx(1.0)
    assert m["vt_out"] == pytest.approx(5 / 7)
    assert m["wr_out"] == pytest.approx(5 / 7)
    g = routh_metrics([1.0, 0.0, -2.4], [0.0, 0.0, 0.0], "golf", ex=0.2, mu=1.0)  # grips: the slip reversed
    assert g["removal"] == pytest.approx(1.2)
    assert g["vt_out"] == pytest.approx(1 - 1.2 * 2 / 7)
    s = routh_metrics([1.0, 0.0, -0.1], [0.0, 0.0, 0.0], "golf", ex=0.2, mu=0.1)  # slides: μ-limited
    assert s["vt_out"] == pytest.approx(1 - 0.1 * 1.8 * 0.1)
