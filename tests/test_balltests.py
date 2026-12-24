"""control/balltests.py: the one table of the ball tests, and the program a test and a seed make of it."""

import json
import math

import numpy as np
import pytest

from control import balltests as bt
from control.pointplan import LET_GO_MM, THROW_JERK
from control.reference import Path, asks, check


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
    far = 60 if test == "H1" else 90
    for seed in range(20):
        p = bt.program(test, seed)
        assert len(p.targets) == len(p.pushes) == round(p.secs / bt.PUSH_EVERY_S)
        for (t0, x, y), (t, vx, vy) in zip(p.targets, p.pushes, strict=True):
            assert t - t0 == pytest.approx(bt.PUSH_AT_S) and math.hypot(vx, vy) == pytest.approx(speed, abs=0.1)
            assert math.hypot(x, y) == pytest.approx(far, abs=0.1) and far <= bt.REACH_MM
            assert x * vx + y * vy == pytest.approx(-far * speed, rel=1e-2), "toward the centre"
        run_up = (far + LET_GO_MM) / speed + math.sqrt(speed / THROW_JERK)
        assert bt.PUSH_AT_S + bt.PUSH_WAIT_S + run_up + bt.BACK_S <= bt.PUSH_EVERY_S, "the whole of BACK_S is seen"


def test_a_seed_is_one_program_and_another_seed_another():
    assert bt.program("G4", 7) == bt.program("G4", 7)
    assert len({bt.program("G4", s).targets for s in range(20)}) == 20
    assert bt.program("G4", 0).targets[0] == (0.0, 56.0, -27.8), "a kept result and its seed name one program"


def test_a_program_kept_before_there_were_pushes_is_read_back():
    old = bt.program("G4", 2).to_dict()
    del old["pushes"]
    assert bt.Program.from_dict(old) == bt.program("G4", 2)


FOLLOWS = {f"F{n}": x for n, x in enumerate(bt.LEVELS["F"], 1) if isinstance(x, bt.Follow)}
PLAIN = [t for t, x in FOLLOWS.items() if not x.do]


def way(test: str, seed: int = 0) -> Path:
    p = bt.program(test, seed)
    assert p.path is not None and p.targets == p.pushes == () and p.path.duration == p.secs
    return p.path


@pytest.mark.parametrize("test", list(FOLLOWS))
def test_a_path_goes_as_far_as_its_level_says_and_every_seed_turns_the_same_path(test):
    t = np.arange(0.0, bt.SECS, 0.01)
    r = way(test).at(t, kicked=False)[0]
    assert np.hypot(*r.T).max() == pytest.approx(FOLLOWS[test].size, abs=0.5)
    bearings = []
    for seed in range(1, 20):
        turned = way(test, seed).at(t, kicked=False)[0]
        turn = np.angle(np.sum((turned @ (1, 1j)) * np.conj(r @ (1, 1j))))
        c, s = np.cos(turn), np.sin(turn)
        assert np.allclose(r @ np.array([[c, s], [-s, c]]), turned, atol=0.01)
        bearings.append(turn)
    assert np.ptp(bearings) > math.pi, "the seeds go round the plate"


@pytest.mark.parametrize("test", PLAIN)
def test_a_path_that_is_not_handled_goes_round_once_a_lap(test):
    lap, ramp, p = FOLLOWS[test].lap, FOLLOWS[test].ramp, way(test)
    t = np.arange(ramp, bt.SECS - ramp - lap, 0.01)
    assert p.changes == () and p.kicks == () and np.allclose(p.at(t)[0], p.at(t + lap)[0], atol=1e-6)


def test_each_plain_level_of_f_is_faster_than_the_one_before_and_the_first_six_ask_more_tilt():
    """The numbers the levels were set by: the largest the path asks of the ball, of any seed (a turn changes none of them)."""
    most = [asks(way(t)) for t in PLAIN]
    assert [round(a["speed"]) for a in most] == [42, 94, 133, 151, 184, 209, 251, 298, 342, 370, 393, 419, 465]
    assert [round(a["accel"]) for a in most[:6]] == [80, 197, 332, 414, 507, 756]


@pytest.mark.parametrize("test", ["F14", "F15", "F16", "F17"])
def test_the_levels_that_find_the_limit_ask_most_of_the_plate_in_their_full_laps(test):
    """#1987: grown in 3 s they asked for 7 to 14 % more tilt speed than a full lap, and the ball was at the rail before there was one."""
    x, dt = FOLLOWS[test], 0.002
    t = np.arange(0.0, bt.SECS, dt)
    turning = np.linalg.norm(np.gradient(way(test).at(t)[2], dt, axis=0), axis=1)
    full = (t > x.ramp) & (t < bt.SECS - x.ramp)
    assert turning.max() < 1.02 * turning[full].max() and full.sum() * dt > 7 * x.lap


def test_the_plate_can_give_every_level_of_f_and_the_last_takes_all_but_the_whole_cone():
    tilt = 2289.0  # mm/s²: the tennis ball in the certified cone
    for test in FOLLOWS:
        for seed in range(20):
            check(way(test, seed), tilt, bt.REACH_MM)
    assert asks(way(PLAIN[-1]))["accel"] > 0.94 * tilt


def test_a_handled_path_is_handled_every_4_s_once_it_is_at_its_size():
    times = [5.0, 9.0, 13.0, 17.0]
    by = {x.do: way(t) for t, x in FOLLOWS.items() if x.do}
    assert set(by) == {"stop", "back", "change", "push"}
    assert [c.at for c in by["stop"].changes] == sorted([*times, *(t + bt.REST_ON_WAY_S for t in times)])
    assert [c.at for c in by["back"].changes] == [c.at for c in by["change"].changes] == times
    assert [k.at for k in by["push"].kicks] == times and by["push"].changes == ()
    assert not np.array(by["stop"].at(np.array([5.75, 9.75, 13.75, 17.75]))[1:]).round(3).any(), "at rest between"
    turns = [[k for k, _, _ in c.terms] for c in (by["back"], *by["back"].changes)]
    assert turns == [[1], [-1], [1], [-1], [1]]
    over_to = [(len(c.terms), c.lap) for c in by["change"].changes]
    assert over_to == [(4, 3.2), (8, 7.5), (1, 2.4), (4, 3.2)], "8, irregular, circle, 8, each at its own lap"


def test_a_push_off_the_path_has_the_levels_speed_on_a_bearing_of_the_seeds():
    test = next(t for t, x in FOLLOWS.items() if x.do == "push")
    kicks = [k for seed in range(20) for k in way(test, seed).kicks]
    assert {round(math.hypot(k.vx, k.vy)) for k in kicks} == {150} == {FOLLOWS[test].speed}
    bearings = np.sort([math.atan2(k.vy, k.vx) for k in kicks])
    assert np.diff(bearings).max() < 0.7 and way(test, 3) == way(test, 3)


def test_the_speed_of_a_circle_is_known_and_no_other_level_has_one():
    assert bt.round_speed("F1") == pytest.approx(2 * math.pi * 40 / 6)
    circles = [t for t in bt.TESTS if bt.round_speed(t) is not None]
    assert circles == [t for t in PLAIN if FOLLOWS[t].shape == "circle"] and len(circles) >= 6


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
