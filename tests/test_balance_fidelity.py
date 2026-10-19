"""balance/fidelity.py's contact reader: a trace without a full contact raises with a reason."""

import numpy as np
import pytest

from balance.fidelity import _crossings


def test_crossings_of_a_bounce():
    t = np.arange(10) * 1e-4
    gap = np.array([4, 2, -1, -3, -2, -1, 1, 3, 5, 7], float) * 1e-3
    vz = np.array([-5, -5, -5, -3, 0, 3, 5, 5, 5, 5], float)
    t_on, t_off, v_in, v_out, depth = _crossings(t, gap, vz)
    assert 1e-4 < t_on < 2e-4 < t_off < 6e-4 and v_in < 0 < v_out and depth == pytest.approx(3e-3)


@pytest.mark.parametrize("gap,why", [([4, 3, 2, 1, 2, 3], "never touched"),
                                     ([4, 2, -1, -3, -2, -1], "had not ended")])
def test_crossings_without_a_full_contact_raises_instead_of_none(gap, why):
    gap = np.array(gap, float) * 1e-3
    with pytest.raises(RuntimeError, match=why):
        _crossings(np.arange(len(gap)) * 1e-4, gap, np.zeros(len(gap)))
