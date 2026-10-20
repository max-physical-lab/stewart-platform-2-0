"""host/retzone.py: the natural landing and the zone's candidate order."""

import numpy as np
import pytest

from host.retzone import MAX, RINGS, natural, queue


def test_a_drop_lands_where_it_fell_and_a_throw_downstream():
    assert natural([10.0, -5.0, 500.0], [0.0, 0.0, 0.0], 0.0, 20.0, 0.8) == pytest.approx([10.0, -5.0])
    p, v, e = np.array([0.0, 0.0, 120.0]), np.array([-1000.0, 0.0, -3000.0]), 0.8
    t_c = (-3000 + np.sqrt(3000 ** 2 + 2 * 9810 * 100)) / 9810
    vzc = 3000 + 9810 * t_c
    assert natural(p, v, 0.0, 20.0, e) == pytest.approx([-1000.0 * (t_c + 2 * e * vzc / 9810), 0.0])


def test_the_queue_starts_toward_the_natural_landing_on_the_middle_ring():
    q = queue([0.0, 1000.0, 0.0], [-2000.0, 1000.0], 300.0)
    assert len(q) == MAX and len({tuple(np.round(x, 6)) for x in q}) == MAX
    assert q[0][:2] == pytest.approx([-RINGS[0], 0.0])
    assert all(np.hypot(*x[:2]) <= 300.0 + 1e-9 and x[2] == 0 for x in q)
    assert [round(float(np.hypot(*x[:2]))) for x in q[:4]] == [150, 200, 100, 250]


def test_a_smaller_zone_scales_the_rings():
    assert max(np.hypot(*x[:2]) for x in queue([0.0, 0.0, 0.0], [1.0, 0.0], 150.0)) == pytest.approx(150.0)
