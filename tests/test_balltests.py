"""control/balltests.py: the one table of the ball tests, and the program a test and a seed make of it."""

import json
import math

import numpy as np
import pytest

from control import balltests as bt
from control.pointplan import THROW_JERK
from control.reference import check


def steps(p: bt.Program) -> list[float]:
    """The length of each move the program asks, from CENTRE on."""
    points = [bt.CENTRE, *((x, y) for _, x, y in p.targets)]
    return [math.dist(a, b) for a, b in zip(points, points[1:], strict=False)]


@pytest.mark.parametrize("test", [t for t in bt.TESTS if t[0] == "G"])
def test_a_program_asks_the_levels_steps_at_its_rate_inside_the_reach(test):
    level = bt.LEVELS["G"][int(test[1:]) - 1]
    assert isinstance(level, bt.Goals)
    for seed in range(20):
        p = bt.program(test, seed)
        assert max(math.hypot(x, y) for _, x, y in p.targets) <= bt.REACH_MM + 0.1
        out = p.targets if level.back is None else p.targets[::2]
        assert [t for t, _, _ in out] == pytest.approx([n * level.every for n in range(len(out))])
        assert out[-1][0] + level.every <= p.secs + 1e-6 and len(out) == round(bt.SECS / level.every)
        lo, hi = level.step
        for n, d in enumerate(steps(p)):  # (from CENTRE the far side is only the reach away)
            assert min(lo, bt.REACH_MM if n == 0 else lo) - 0.2 <= d <= hi + 0.2, (seed, n, d)


def test_the_third_level_calls_the_ball_home_after_its_1_2_s():
    p = bt.program("G3", 0)
    assert all((x, y) == bt.CENTRE for _, x, y in p.targets[1::2])
    assert [b[0] - a[0] for a, b in zip(p.targets[::2], p.targets[1::2], strict=True)] == pytest.approx([1.2] * 6)


def test_the_last_level_goes_from_side_to_side():
    p = bt.program("G6", 3)
    for (_, x, y), (_, u, v) in zip(p.targets, p.targets[1:], strict=False):
        assert math.hypot(x + u, y + v) < 0.5 and math.hypot(x, y) == pytest.approx(bt.REACH_MM, abs=0.2)


@pytest.mark.parametrize("test", [t for t in bt.TESTS if t[0] == "H"])
def test_a_push_goes_through_the_centre_from_its_run_up_and_the_ball_is_home_before_the_next(test):
    speed = {"H1": 50, "H2": 100, "H3": 150, "H4": 200, "H5": 250, "H6": 300}[test]
    for seed in range(20):
        p = bt.program(test, seed)
        assert len(p.targets) == len(p.pushes) == round(p.secs / bt.PUSH_EVERY_S)
        for (t0, x, y), (t, vx, vy) in zip(p.targets, p.pushes, strict=True):
            assert t - t0 == pytest.approx(bt.PUSH_AT_S) and math.hypot(vx, vy) == pytest.approx(speed, abs=0.1)
            assert math.hypot(x, y) == pytest.approx(bt.PUSH_FROM_MM, abs=0.1) and bt.PUSH_FROM_MM <= bt.REACH_MM
            assert x * vx + y * vy == pytest.approx(-bt.PUSH_FROM_MM * speed, rel=1e-2), "toward the centre"
        run_up = bt.PUSH_FROM_MM / speed + math.sqrt(speed / THROW_JERK)
        assert bt.PUSH_AT_S + bt.PUSH_WAIT_S + run_up + bt.BACK_S <= bt.PUSH_EVERY_S, "the whole of BACK_S is seen"


def test_a_seed_is_one_program_and_another_seed_another():
    assert bt.program("G4", 7) == bt.program("G4", 7)
    assert len({bt.program("G4", s).targets for s in range(20)}) == 20
    assert bt.program("G4", 0).targets[0] == (0.0, 56.0, -27.8), "a kept result and its seed name one program"


def test_a_program_kept_before_there_were_pushes_is_read_back():
    old = bt.program("G4", 2).to_dict()
    del old["pushes"]
    assert bt.Program.from_dict(old) == bt.program("G4", 2)


FOLLOWS = [t for t in bt.TESTS if t[0] == "F"]


@pytest.mark.parametrize("test", FOLLOWS)
def test_a_path_goes_at_its_levels_size_and_lap_and_every_seed_turns_the_same_path(test):
    level = bt.LEVELS["F"][int(test[1:]) - 1]
    assert isinstance(level, bt.Follow)
    t = np.arange(0.0, bt.SECS, 0.01)
    base = bt.program(test, 0)
    assert base.path is not None and base.targets == () and base.path.duration == base.secs
    r = base.path.at(t)[0]
    assert np.hypot(*r.T).max() == pytest.approx(level.size, abs=0.2)
    at_size = t[(t >= bt.RAMP_S) & (t < bt.SECS - bt.RAMP_S - level.lap)]
    assert np.allclose(base.path.at(at_size)[0], base.path.at(at_size + level.lap)[0], atol=1e-6)
    bearings = []
    for seed in range(1, 20):
        q = bt.program(test, seed).path
        assert q is not None
        turned = q.at(t)[0]
        turn = np.angle(np.sum((turned @ (1, 1j)) * np.conj(r @ (1, 1j))))
        c, s = np.cos(turn), np.sin(turn)
        assert np.allclose(r @ np.array([[c, s], [-s, c]]), turned, atol=0.01)
        bearings.append(turn)
    assert np.ptp(bearings) > math.pi, "the seeds go round the plate"


def test_each_level_of_f_is_faster_and_asks_more_tilt_than_the_one_before():
    """The numbers the levels were set by: the largest the path asks of the ball, of any seed (a turn changes none of them)."""
    tennis = (2289.0, 4699.0, 174455.0)
    paths = [bt.program(t, 0).path for t in FOLLOWS]
    asks = [check(p, *tennis, bt.REACH_MM) for p in paths if p is not None]
    assert [round(a["speed"]) for a in asks] == [42, 94, 133, 151, 184, 209]
    assert [round(a["accel"]) for a in asks] == [80, 197, 332, 414, 507, 756]


def test_a_program_kept_in_a_tape_is_read_back_whole():
    for test in bt.TESTS:
        p = bt.program(test, 2)
        assert bt.Program.from_dict(json.loads(json.dumps(p.to_dict()))) == p
        if p.path is None:  # (a tape of G made when there were no paths)
            assert bt.Program.from_dict({k: v for k, v in p.to_dict().items() if k not in ("path", "off_mm")}) == p


def test_the_irregular_path_is_one_path_on_every_machine():
    path = bt.program("F5", 0).path
    assert path is not None and path.at(10.0)[0] == pytest.approx((5.2511, 15.0435), abs=1e-3), (
        "a kept result and its seed name one program"
    )


@pytest.mark.parametrize("bad", [("G7", 0), ("G0", 0), ("g1", 0), ("", 0), ("G1", -1), ("G1", 1.5), ("G1", True)])
def test_what_is_no_test_or_no_seed_is_refused(bad):
    with pytest.raises(ValueError, match="test|seed"):
        bt.program(*bad)
