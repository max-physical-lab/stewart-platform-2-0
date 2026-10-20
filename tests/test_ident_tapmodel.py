"""ident/tapmodel.py: the response surface still says what the simulated machine's tap rings at (a plant, rig or servo.json
change that moved it fails here: rebuild with `sh tools/lane.sh 8 uv run python -m ident.tapmodel build`). Heavy: lane."""

import pytest

from ident import tapmodel

OFF_GRID = [(0.85, 1.2, 0.9), (1.2, 0.8, 1.15), (1.0, 1.0, 1.0)]


@pytest.mark.parametrize("scales", OFF_GRID)
def test_the_surface_predicts_a_fresh_tap(scales):
    f, s = tapmodel.tap_of(scales)
    pf, ps = tapmodel.predict(*scales)
    assert abs(pf / f - 1) < 0.02 and abs(ps / s - 1) < 0.04, ((f, s), (pf, ps))
