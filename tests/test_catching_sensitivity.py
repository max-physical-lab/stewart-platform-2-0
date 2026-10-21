"""catching/sensitivity.py: a frontier output's name gives the quantity moved; the tolerance is the last tolerated step
outward from the nominal, before the first that is not."""

from catching.sensitivity import _side, step, tolerated


def test_the_name_gives_the_step():
    assert step("frontier-default-lv0.2887.json") is None
    assert step("frontier-default-lv0.2887-j00.5.json") == ("j0", 0.5)
    assert step("frontier-default-lv0.2887-zero0.25.json") == ("zero", 0.25)
    assert step("frontier-default-lv0.2887-z-3.json") == ("z", -3.0)
    assert step("frontier-default-lv0.2887-t_ms-2.json") == ("t_ms", -2.0)
    assert step("frontier-default-lv0-torque3.json") == ("torque", 3.0)


def test_tolerance_walks_outward_and_stops_at_the_first_miss():
    steps = [(0.25, True), (0.5, False), (1.0, True)]  # (a lucky draw past the first miss does not extend it)
    assert _side(steps, 0.0, 1, "°") == "0.25 ° ✓; ✗ 0.5"
    assert _side([(-3.0, False), (-1.0, True), (1.0, True)], 0.0, -1, "mm") == "-1 mm ✓; ✗ -3"
    assert _side([(5.0, True), (60.0, True)], None, 1, "ms") == "60 ms ✓"
    assert tolerated({"delta": -1.5, "hi": 0.4}) and not tolerated({"delta": -1.0, "hi": -0.1})
    assert not tolerated({"delta": -2.5, "hi": 0.5})
