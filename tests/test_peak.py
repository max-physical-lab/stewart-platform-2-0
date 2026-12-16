"""core/peak.py: the parabola through a scan's best point, and no answer where the scan did not bracket one."""

import numpy as np
import pytest

from core.peak import parabola_vertex


def test_vertex_of_a_parabola_is_exact():
    x = np.arange(5.0)
    assert parabola_vertex((x - 2.3) ** 2, 2) == pytest.approx(0.3)
    assert parabola_vertex((x - 1.8) ** 2, 2) == pytest.approx(-0.2)


@pytest.mark.parametrize(
    "c, i", [([1.0, 2.0, 3.0], 0), ([3.0, 2.0, 1.0], 2), ([1.0, 1.0, 1.0], 1), ([1.0, 2.0, 1.0], 1)]
)
def test_no_vertex_at_an_edge_or_without_a_minimum(c, i):
    assert parabola_vertex(c, i) is None
