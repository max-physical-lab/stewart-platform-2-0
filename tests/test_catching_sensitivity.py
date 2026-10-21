"""catching/sensitivity.py: a frontier output's name gives the quantity moved (shards refused); rows pair strictly; the
tolerance is the last tolerated step outward from the nominal, before the first that is not (a later ✓ marked non-monotone)."""

import numpy as np
import pytest

from catching.sensitivity import MARGIN, _side, paired, step, tolerated


def test_the_name_gives_the_step():
    assert step("frontier-default-lv0.2887.json") is None
    assert step("frontier-default-lv0.2887-j00.5.json") == ("j0", 0.5)
    assert step("frontier-default-lv0.2887-zero0.25.json") == ("zero", 0.25)
    assert step("frontier-default-lv0.2887-z-3.json") == ("z", -3.0)
    assert step("frontier-default-lv0.2887-t_ms-2.json") == ("t_ms", -2.0)
    assert step("frontier-default-lv0-torque3.json") == ("torque", 3.0)
    with pytest.raises(ValueError, match="merge shards first"):
        step("frontier-default-lv0.2887-zero1.0of4.json")


def test_tolerance_walks_outward_and_stops_at_the_first_miss():
    assert _side([(0.25, True), (0.5, False), (1.0, True)], 0.0, 1, "°") == "0.25 ° ✓; ✗ 0.5 (non-monotone: ✓ at 1)"
    assert _side([(-3.0, False), (-1.0, True), (1.0, True)], 0.0, -1, "mm") == "-1 mm ✓; ✗ -3"
    assert _side([(5.0, True), (60.0, True)], None, 1, "ms") == "60 ms ✓"


def test_the_boundaries():
    assert tolerated({"delta": -MARGIN, "hi": 0.0})  # at both edges: tolerated
    assert not tolerated({"delta": -MARGIN - 1e-9, "hi": 0.0}) and not tolerated({"delta": -1.0, "hi": -1e-9})


def test_pairing_is_strict_and_counts_by_trial():
    base = {("golf", 300.0, 0.0, 0.0, i): True for i in range(10)} | {("pingpong", 300.0, 0.0, 0.0, 0): False}
    row = dict(base) | {("golf", 300.0, 0.0, 0.0, 0): False, ("golf", 300.0, 0.0, 0.0, 1): False,
                        ("pingpong", 300.0, 0.0, 0.0, 0): True}
    s = paired(base, row, np.random.default_rng(0))
    assert (s["won"], s["lost"], s["n"]) == (1, 2, 11) and s["delta"] == pytest.approx(-100 / 11)
    with pytest.raises(ValueError, match="not the same draws"):
        paired(base, {k: v for k, v in row.items() if k[0] == "golf"}, np.random.default_rng(0))  # a ball dropped
    with pytest.raises(ValueError, match="empty"):
        paired({}, {}, np.random.default_rng(0))
