"""vision/score.is_hit: the one rule that says a detection is the ball, checked at its boundaries."""

import numpy as np
import pytest

from vision import score


def test_centre_error_at_the_tolerance_is_a_hit():
    assert score.is_hit(3.0, 3.0)


def test_centre_error_just_above_the_tolerance_is_not_a_hit():
    assert not score.is_hit(np.nextafter(3.0, np.inf), 3.0)


def test_nan_centre_error_is_not_a_hit():
    assert not score.is_hit(np.nan, 3.0)


@pytest.mark.parametrize("ratio", [2 / 3, 1.0, 1.5])
def test_ratio_inside_the_band_including_its_edges_is_a_hit(ratio):
    assert score.is_hit(0.0, 1.0, ratio)


@pytest.mark.parametrize("ratio", [np.nextafter(2 / 3, 0.0), np.nextafter(1.5, np.inf), 2.0])
def test_ratio_outside_the_band_is_not_a_hit(ratio):
    assert not score.is_hit(0.0, 1.0, ratio)


def test_nan_ratio_is_not_a_hit():
    assert not score.is_hit(0.0, 1.0, np.nan)


def test_without_a_ratio_only_the_centre_counts():
    assert score.is_hit(0.5, 1.0) and not score.is_hit(2.0, 1.0)
