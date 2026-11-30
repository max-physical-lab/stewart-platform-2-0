"""host/level.py: the trim ramp."""

import numpy as np
import pytest

from host.level import RAMP, ramp


def test_the_ramp_is_rate_limited_and_ends_in_none():
    assert ramp(None, np.full(6, 0.01), 1 / 800) == pytest.approx(np.full(6, RAMP / 800))
    cur = np.full(6, RAMP / 1600)
    assert ramp(cur, None, 1 / 800) is None and ramp(None, None, 1 / 800) is None
