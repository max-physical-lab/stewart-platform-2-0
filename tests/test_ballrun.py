"""bench/ballrun.py: the pushes of a run and the video's clock."""

import numpy as np
import pytest

from bench.ballrun import clock_offset, pushes


def test_a_push_is_a_rest_then_past_far_then_a_rest_and_the_start_is_none():
    t = np.arange(0.0, 6.0, 0.01)
    r = np.interp(t, [0, 1, 2, 2.2, 3, 4, 4.3, 4.6, 6], [60, 5, 5, 90, 5, 5, 25, 5, 5])  # (the start at 60; a push to 90; a 25 mm wobble)
    ((i, k),) = pushes(t, r)
    assert 2.0 < t[i] < 2.2 and 2.7 < t[k] < 3.0


def test_the_video_is_joined_by_the_one_constant_and_another_run_is_refused():
    rng = np.random.default_rng(1)
    t = np.cumsum(rng.uniform(0.006, 0.010, 900))
    mono = 5000.0 + np.sort(np.concatenate([t, rng.uniform(t[0], t[-1], 300)]))  # (the video holds frames the ball head dropped)
    assert clock_offset(mono, t) == pytest.approx(5000.0, abs=1e-4)
    with pytest.raises(ValueError, match="not this tape's"):
        clock_offset(5000.0 + np.cumsum(rng.uniform(0.006, 0.010, 900)), t)
