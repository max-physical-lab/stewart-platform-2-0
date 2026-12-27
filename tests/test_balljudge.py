"""host/base/balljudge.py: the verdict on a ball test's run, from what the camera saw. Synthetic balls: each goes to every point told on a straight line
in `reach` s and stays there."""

from __future__ import annotations

import json
import math
import re
from typing import Any

import numpy as np
import pytest

from control.balltests import LEVELS, TESTS, Follow, Program, program
from host.base.balljudge import judge, said
from host.base.ballmarks import precision, precision_said


def ball(p: Program, reach: float = 0.8, hz: float = 125.0) -> np.ndarray:
    """(t, x, y) of a ball that obeys `p`."""
    t = np.arange(0.0, p.secs, 1 / hz)
    xy, at = np.zeros((len(t), 2)), np.zeros(2)
    for k, (when, *to) in enumerate(p.targets):
        until = p.targets[k + 1][0] if k + 1 < len(p.targets) else np.inf
        m = (t >= when) & (t < until)
        go = np.clip((t[m] - when) / reach, 0, 1)[:, None]
        xy[m] = at + go * (np.array(to) - at)
        at = xy[m][-1]
    return np.column_stack([t, xy])


def along(p: Program, late: float = 0.0, off: float = 0.0, hz: float = 125.0) -> np.ndarray:
    """(t, x, y) of a ball that follows `p`'s path `late` s after it, `off` mm to its right."""
    assert p.path is not None
    t = np.arange(0.0, p.secs, 1 / hz)
    return np.column_stack([t, p.path.at(t - late)[0] + [off, 0.0]])


FOLLOWS = [t for t in TESTS if t[0] == "F"]
HANDLED = {x.do: f"F{n}" for n, x in enumerate(LEVELS["F"], 1) if isinstance(x, Follow)}
KICKED = HANDLED["push"]


@pytest.mark.parametrize("test", [t for t in FOLLOWS if t != KICKED])
@pytest.mark.parametrize("late", [-0.03, 0.0, 0.055, 0.29])
def test_how_late_a_ball_comes_after_its_path_is_told_to_the_millisecond(test, late):
    p = program(test, 1)
    v = judge(p, along(p, late), p.secs)
    assert v["path"]["lag_ms"] == pytest.approx(1e3 * late, abs=1) and v["rail"]["contacts"] == 0
    if late <= 0 or (late < 0.1 and test in FOLLOWS[:6]):  # (the faster ones have gone too far by then)
        assert v["ok"] and [c["ok"] for c in v["checks"]] == [True] * 5 and json.loads(json.dumps(v)) == v, v


def test_the_shaking_told_is_that_from_one_and_a_half_to_six_hertz():
    p = program("F2", 1)
    t = np.arange(0.0, p.secs, 1 / 800)
    slow, shaking, fast = (a * np.sin(2 * np.pi * f * t) for a, f in ((5.0, 0.5), (0.5, 3.0), (0.02, 15.0)))
    v = judge(p, along(p), p.secs, tilt=np.column_stack([t, slow + shaking + fast, slow]))
    assert v["shake_deg_s"] == pytest.approx(0.5 * 2 * np.pi * 3.0 / math.sqrt(2), rel=0.03) and v["ok"], v


def test_a_lag_longer_than_any_looked_for_is_none():
    p = program("F2", 1)
    v = judge(p, along(p, 0.7), p.secs)
    assert v["path"]["lag_ms"] is None and "no lag fits" in said(v)


@pytest.mark.parametrize(("off", "ok"), [(14.9, True), (15.2, False)])
def test_a_ball_beside_its_path_fails_past_15_mm_rms(off, ok):
    p = program("F1", 0)
    v = judge(p, along(p, 0.0, off), p.secs)
    assert v["ok"] is ok and v["path"]["rms_mm"] == off and v["path"]["lag_ms"] == pytest.approx(0, abs=2)
    if ok:
        words = r"F1 seed 0: passed \(14\.9 mm rms off the path, at most 14\.9 mm at [\d.]+ s, 0 ms behind\)"
        assert re.fullmatch(words, said(v)), said(v)  # (as far off at every moment: any of them is the farthest)
    else:
        assert (
            v["fail"]["why"] == "off" and v["void"] is None and "asked: rms distance off the path (mm) <= 15" in said(v)
        )


@pytest.mark.parametrize(("off", "ok"), [(39.0, True), (41.0, False)])
def test_one_moment_more_than_40_mm_off_the_path_fails_the_run_and_is_named(off, ok):
    p = program("F4", 0)
    s = along(p)
    away = (s[:, 0] > 12.0) & (s[:, 0] < 12.2)
    s[away, 1:] *= 1 - off / 60.0  # (toward the centre: never at the rail)
    v = judge(p, s, p.secs)
    assert (
        v["ok"] is ok
        and v["path"]["max_mm"] == pytest.approx(off, abs=0.1)
        and v["path"]["at_s"] == pytest.approx(12.1, abs=0.1)
    )
    assert ok or (v["fail"]["mark"].startswith("largest") and v["checks"][-2]["ok"] and not v["checks"][-1]["ok"])


def knocked(p: Program, *, given: float = 1.0, out: float = 30.0, back: float = 1.0) -> np.ndarray:
    """(t, x, y) of a ball that takes each run-up of `p`'s path at `given` of its speed, then goes `out` mm off the path and is back on it `back` s after."""
    assert p.path is not None
    t = np.arange(0.0, p.secs, 0.008)
    plain, asked = (p.path.at(t, kicked=x)[0] for x in (False, True))
    xy = plain + given * (asked - plain)
    for k in p.path.kicks:
        v = np.array([k.vx, k.vy]) / math.hypot(k.vx, k.vy)
        moves = [0.0, out / (given * math.hypot(k.vx, k.vy)), back, back + 0.1]
        m = (t >= k.at) & (t <= k.at + back + 0.1)
        xy[m] += np.outer(np.interp(t[m] - k.at, moves, [0.0, out, 20.5, 0.0]), v)
    return np.column_stack([t, xy])


def test_a_push_off_the_path_is_judged_from_the_path_and_the_rest_of_the_run_with_it():
    p = program(KICKED, 1)
    assert p.path is not None
    v = judge(p, knocked(p), p.secs)
    assert v["ok"] and v["void"] is None and json.loads(json.dumps(v)) == v, v
    for one, k in zip(v["pushes"], p.path.kicks, strict=True):
        assert one["asked_mm_s"] == round(math.hypot(k.vx, k.vy)) and one["mm_s"] == pytest.approx(150, rel=0.05)
        assert one["out_mm"] == pytest.approx(30, abs=1) and one["back_s"] == pytest.approx(1.0, abs=0.05)
    assert v["path"]["max_mm"] == pytest.approx(30, abs=1) and "4 of 4" in [c["value"] for c in v["checks"]]


@pytest.mark.parametrize(("how", "why"), [({"back": 1.8}, "away"), ({"out": 45.0}, "off")], ids=["late", "far"])
def test_a_ball_pushed_off_its_path_that_is_late_or_goes_too_far_has_failed(how, why):
    p = program(KICKED, 1)
    v = judge(p, knocked(p, **how), p.secs)
    assert not v["ok"] and v["void"] is None and v["fail"]["why"] == why, v


def test_a_push_off_the_path_that_gave_too_little_makes_the_run_void():
    p = program(KICKED, 1)
    v = judge(p, knocked(p, given=0.6, out=20.0), p.secs)
    assert "push 1 gave the ball" in v["void"] and "of the 150 asked" in v["void"] and "fail" not in v


def test_a_ball_at_the_rail_on_a_path_is_told_with_what_the_path_asked_last():
    for test, words in ((KICKED, "after push 1, of 150 mm/s"), (HANDLED["stop"], "after change 1 of its path began")):
        p = program(test, 0)
        assert p.path is not None
        first = (p.path.kicks or p.path.changes)[0].at
        s = along(p)
        s[(s[:, 0] > first + 0.3) & (s[:, 0] < first + 0.5), 1:] = [125.0, 0.0]
        v = judge(p, s, p.secs)
        assert v["fail"]["why"] == "rail" and words in said(v), said(v)


def test_how_precise_the_ball_is_followed_is_the_speed_at_which_it_passes_5_and_10_mm():
    def of_runs(rms: dict[str, tuple[float, ...]], **more: Any) -> list[dict[str, Any]]:
        still = {"void": None, "rail": {"contacts": 0}, **more}
        return precision([{"test": test, "path": {"rms_mm": x}, **still} for test, each in rms.items() for x in each])

    # (F3 is no circle: not read; of F2 the median run)
    of = of_runs({"F1": (2.0,), "F2": (1.0, 4.0, 9.0), "F3": (30.0,), "F4": (6.0,), "F6": (7.0,), "F7": (12.0,)})
    speed = [2 * math.pi * r / lap for r, lap in ((60.0, 4.0), (60.0, 2.5), (60.0, 1.8), (60.0, 1.5))]
    assert [x["mm_s"] for x in of] == [
        round((speed[0] + speed[1]) / 2),
        round(speed[2] + 0.6 * (speed[3] - speed[2])),
    ]
    assert precision_said(of) == "rms off the path under 5 mm up to 123 mm/s, under 10 mm up to 235 mm/s"
    assert precision_said(of_runs({"F1": (2.0,), "F2": (7.0,)})).endswith("under 10 mm up to at least 94 mm/s")
    assert of_runs({"F1": (10.0,)})[0] == {"under_mm": 5.0, "mm_s": 21, "at_least": False}, "from rest, where it is 0"
    assert of_runs({"F3": (2.0,)}) == [] and of_runs({"F1": (2.0,)}, void="the camera") == []


def test_a_level_at_which_the_ball_is_dropped_counts_as_no_precision_however_near_it_was_until_then():
    def run(test: str, rms: float | None, contacts: int = 0) -> dict[str, Any]:
        return {"test": test, "void": None, "path": {"rms_mm": rms}, "rail": {"contacts": contacts}}

    of = precision([run("F1", 2.0), run("F2", 3.0), run("F4", 1.0, contacts=1), run("F4", None)])
    assert of == [{"under_mm": mm, "mm_s": 94, "at_least": False} for mm in (5.0, 10.0)]


def test_the_rail_and_the_cameras_blindness_come_before_the_path():
    p = program("F6", 0)
    s = along(p)
    assert "95 %" in judge(p, blind(s, 5.0, 7.0), p.secs)["void"]
    s[(s[:, 0] > 9.0) & (s[:, 0] < 9.5), 1:] = [125.0, 0.0]
    v = judge(p, s, p.secs)
    assert v["fail"]["why"] == "rail" and "told_s" not in v["fail"] and "at the rail at 9" in said(v)
    nothing = judge(p, [], p.secs)
    assert nothing["void"] is not None and nothing["path"]["rms_mm"] is None and "void" in said(nothing)


@pytest.mark.parametrize("test", ["G1", "G2", "G3", "G4", "G5", "G6"])
def test_a_ball_that_does_as_told_passes_every_level(test):
    p = program(test, 1)
    v = judge(p, ball(p), p.secs)
    assert v["ok"] and v["void"] is None and "fail" not in v and all(c["ok"] for c in v["checks"]), v
    assert said(v) == f"{test} seed 1: passed" and json.loads(json.dumps(v)) == v


def test_one_contact_fails_the_run_and_says_where_the_ball_came_from():
    p = program("G4", 0)
    s = ball(p)
    hit = (s[:, 0] >= 7.5) & (s[:, 0] < 7.9)
    s[hit, 1:] = np.outer(110 + 300 * (s[hit, 0] - 7.5), [1.0, 0.0])
    plate = [(7.3 + 0.05 * k, 10.0 + k, 1.0 + k) for k in range(8)]
    v = judge(p, s, p.secs, plate=plate, cap_deg=15.0)
    f = v["fail"]
    assert not v["ok"] and v["void"] is None and f["why"] == "rail" and v["rail"]["contacts"] == 1
    assert f["at_s"] == pytest.approx(7.54, abs=0.02) and f["out_mm"] == pytest.approx(230, abs=3)
    assert (f["point"], f["told_s"]) == (8, pytest.approx(0.54, abs=0.02)) and 59 <= f["step_mm"] <= 101
    assert f["tilt_deg"] == 14.0 and f["behind_deg"] == 5.0 and f["unseen_s"] <= 0.01, f
    assert "at the rail at 7.5" in said(v) and "of 15°" in said(v) and "camera had lost" not in said(v)


@pytest.mark.parametrize(("test", "ok"), [("G1", False), ("G4", True)])
def test_only_the_first_levels_ask_the_ball_to_arrive(test, ok):
    p = program(test, 0)
    v = judge(p, ball(p, reach=2.4), p.secs)
    assert v["ok"] is ok and (ok or v["fail"]["why"] == "late" and v["fail"]["at_s"] == 0.0), v


def test_a_ball_that_leaves_its_point_again_was_not_kept_there():
    p = program("G2", 0)
    s = ball(p)
    s[(s[:, 0] > 7.9) & (s[:, 0] < 8.0), 1] += 12.0
    v = judge(p, s, p.secs)
    assert v["fail"]["at_s"] == 6.0 and v["fail"]["reach_s"] < 1.0 and v["fail"]["out_mm"] == pytest.approx(12, abs=0.2)
    assert v["checks"][-1]["value"] == "7 of 8" and "reached after" in said(v)


def thrown(
    p: Program, *, given: float = 1.0, came: float = 1.0, out: float = 40.0, back: float = 1.0, late: float = 0.0
) -> tuple[np.ndarray, list[tuple[float, float, float]]]:
    """A ball that rests at each point, comes from there (`late` s after its time) at `came` of the speed asked, has `given` of it from 0.07 s before it
    is let go of at the centre, and goes `out` mm past that and straight back to it by `back` s after; and each push: when it was let go of."""
    t = np.arange(0.0, p.secs, 0.008)
    xy, made = np.zeros((len(t), 2)), []
    for (t0, x, y), (when, vx, vy) in zip(p.targets, p.pushes, strict=True):
        v, far = given * np.array([vx, vy]), math.hypot(x, y)
        speed, at = given * math.hypot(vx, vy), when + late
        through = at + (far - 0.07 * speed) / (came * math.hypot(vx, vy)) + 0.07
        moves = [t0, at, through - 0.07, through + out / speed, through + back, through + back + 0.1]
        m = (t >= t0) & (t < t0 + 6.0)
        xy[m] = np.outer(np.interp(t[m], moves, [-far, -far, -0.07 * speed, out, 20.5, 0.0]), v / speed)
        made.append((through, vx, vy))
    return np.column_stack([t, xy]), made


@pytest.mark.parametrize("test", ["H2", "H3", "H4", "H5", "H6"])
def test_a_ball_pushed_and_back_in_time_passes_with_its_speed_and_how_far_it_went(test):
    p = program(test, 1)
    s, made = thrown(p)
    v = judge(p, s, p.secs, pushed=made)
    assert v["ok"] and said(v) == f"{test} seed 1: passed" and json.loads(json.dumps(v)) == v, v
    asked = 50 * int(test[1])
    for one in v["pushes"]:
        assert one["asked_mm_s"] == asked and one["mm_s"] == pytest.approx(asked, rel=0.03)
        assert one["out_mm"] == pytest.approx(40, abs=2) and one["back_s"] == pytest.approx(1.0, abs=0.05)
    assert v["checks"][-1]["value"] == "4 of 4" and "steps" not in v


def test_a_ball_that_is_back_too_late_or_leaves_again_has_failed():
    p = program("H4", 1)
    s, made = thrown(p, back=1.7)
    v = judge(p, s, p.secs, pushed=made)
    assert v["fail"]["why"] == "away" and v["fail"]["back_s"] == pytest.approx(1.7, abs=0.05) and v["void"] is None
    assert "to 200 mm/s, the ball went 39.9 mm out and was back after 1.7" in said(v), said(v)
    s, made = thrown(p)
    s[(s[:, 0] > 5.9) & (s[:, 0] < 5.95), 1:] = [21.0, 0.0]
    assert judge(p, s, p.secs, pushed=made)["fail"]["back_s"] > 1.5


@pytest.mark.parametrize(
    ("test", "came", "given", "back", "said"),
    [
        ("H4", 1.0, 0.7, 1.0, "push 1 gave the ball 140 mm/s of the 200 asked: too slow"),
        ("H4", 0.7, 0.8, 1.0, "ok"),
        ("H4", 1.6, 1.45, 1.0, "ok"),
        ("H4", 1.0, 1.55, 1.0, "ok"),
        ("H1", 1.0, 2.3, 1.0, "ok"),
        ("H4", 1.0, 0.7, 1.7, "away"),
        ("H4", 1.0, 1.45, 1.7, "away"),
        ("H4", 1.0, 1.55, 1.7, "push 1 gave the ball 310 mm/s of the 200 asked: too fast"),
        ("H2", 1.0, 1.45, 1.7, "away"),
        ("H2", 1.0, 1.55, 1.7, "push 1 gave the ball 155 mm/s of the 100 asked: too fast"),
        ("H1", 1.0, 1.9, 1.7, "away"),
        ("H1", 1.0, 2.1, 1.7, "push 1 gave the ball 105 mm/s of the 50 asked: too fast"),
    ],
)
def test_a_push_unlike_the_levels_counts_where_its_answer_is_the_levels_too(test, came, given, back, said):
    """Its speed is the one the ball has from the let-go on. Made good at more than the level's, or not even at less, it has answered."""
    p = program(test, 1)
    s, made = thrown(p, came=came, given=given, out=30.0, back=back)
    v = judge(p, s, p.secs, pushed=made)
    assert ("ok" if v["ok"] else v["void"] or v["fail"]["why"]) == said
    assert v["pushes"][0]["mm_s"] == pytest.approx(given * 50 * int(test[1]), rel=0.03)


def test_a_push_that_was_not_made_makes_the_run_void_and_one_that_waited_for_the_ball_to_rest_does_not():
    p = program("H4", 1)
    s, made = thrown(p)
    v = judge(p, s, p.secs, pushed=[made[0], *made[2:]])
    assert not v["ok"] and "fail" not in v and "push 2 was not made" in v["void"]
    s, made = thrown(p, late=0.5)
    assert judge(p, s, p.secs, pushed=made)["ok"]


@pytest.mark.parametrize(("early", "counts"), [(0.1, True), (0.2, False)])
def test_a_push_let_go_of_with_the_ball_not_at_the_centre_yet_makes_the_run_void(early, counts):
    p = program("H4", 1)
    s, made = thrown(p)
    v = judge(p, s, p.secs, pushed=[(t - early, vx, vy) for t, vx, vy in made])
    assert v["ok"] is counts and (counts or "push 1 was let go of with the ball not where" in v["void"]), v["void"]


@pytest.mark.parametrize(("early", "counts"), [(0.02, True), (-0.02, False)], ids=["just in time", "too late"])
def test_a_push_made_too_late_for_the_whole_of_the_time_to_come_back_was_not_made(early, counts):
    p = program("H4", 1)
    s, made = thrown(p, late=6.0 - 1.8 - 1.5 - 0.45 - early)  # (let go of after 0.45 s, 1.5 s before the next order)
    v = judge(p, s, p.secs, pushed=made)
    assert v["ok"] is counts and (v["void"] is None) is counts
    assert counts or "push 1 was not made" in v["void"]


def test_a_pushed_ball_at_the_rail_has_failed_whatever_the_push_gave_it():
    p = program("H4", 1)
    s, made = thrown(p, given=0.7, out=126.0)
    v = judge(p, s, p.secs, pushed=made)
    f = v["fail"]
    assert v["void"] is None and f["why"] == "rail" and (f["push"], f["asked_mm_s"]) == (1, 200)
    assert "after push 1, of 200 mm/s" in said(v)


def blind(s: np.ndarray, a: float, b: float) -> np.ndarray:
    return s[(s[:, 0] < a) | (s[:, 0] > b)]


def test_a_run_the_camera_did_not_see_is_void_neither_passed_nor_failed():
    p = program("G3", 0)
    v = judge(p, blind(ball(p), 10.0, 11.3), p.secs)
    assert not v["ok"] and "95 %" in v["void"] and "fail" not in v and v["seen_pct"] == pytest.approx(94.6, abs=0.1)
    assert judge(p, blind(ball(p), 10.0, 11.0), p.secs)["ok"]


@pytest.mark.parametrize(("gap", "void"), [((20.0, 23.0), False), ((3.0, 7.0), True)], ids=["after it", "before it"])
def test_a_contact_counts_unless_the_camera_was_blind_on_the_way_to_it(gap, void):
    p = program("G3", 0)
    s = ball(p)
    s[(s[:, 0] > 9.0) & (s[:, 0] < 9.5), 1:] = [125.0, 0.0]
    v = judge(p, blind(s, *gap), p.secs)
    assert (v["void"] is not None) is void and not v["ok"] and v["rail"]["contacts"] == 1


def exposed(*holes: tuple[float, float], hz: float = 120.0) -> tuple[np.ndarray, float]:
    """The frames of a camera that is to give 120 a second, gives `hz`, and none in `holes`."""
    t = np.arange(0.0, 24.0, 1 / hz)
    for a, b in holes:
        t = t[(t <= a) | (t >= b)]
    return t, 120.0


def at_the_rail() -> tuple[Program, np.ndarray]:
    p = program("G3", 0)
    s = ball(p)
    s[(s[:, 0] > 9.0) & (s[:, 0] < 9.5), 1:] = [125.0, 0.0]
    return p, s


@pytest.mark.parametrize(
    ("camera", "void"),
    [
        (exposed(), None),
        (exposed((8.6, 8.82)), "the camera gave 34 of 60 frames in the 0.5 s to 8.8 s"),
        (exposed((8.6, 8.69)), None),  # a hole of less than 0.1 s
        (exposed((8.2, 8.26), (8.5, 8.57)), "45 of 60 frames"),  # two of them within half a second miss more than that
        (exposed((7.0, 7.4)), None),  # worked off by then
        (exposed((9.02, 9.5)), None),  # what came after the contact
        (exposed(hz=100.0), None),
        (exposed(hz=51.0), "25 of 60 frames"),  # REAL, 12-25: thin all along
    ],
)
def test_a_contact_after_too_few_frames_is_the_cameras(camera, void):
    """#2000: a ball the law could not see for a moment counted against the law."""
    p, s = at_the_rail()
    v = judge(p, s, p.secs, camera=camera)
    assert not v["ok"] and v["rail"]["contacts"] == 1 and ("fail" in v) is (void is None)
    assert v["void"] is None if void is None else void in v["void"], v["void"]


@pytest.mark.parametrize(("hole", "void"), [((8.6, 8.75), "22 of 30 frames"), ((8.6, 8.68), None)])
def test_what_is_missing_is_counted_at_the_cameras_own_rate(hole, void):
    p, s = at_the_rail()
    v = judge(p, s, p.secs, camera=(exposed(hole, hz=60.0)[0], 60.0))
    assert v["void"] is None if void is None else void in v["void"], v["void"]


def test_a_contact_just_after_the_start_is_not_the_cameras():
    """Its frames are counted from the start: none is due before it."""
    p = program("G3", 0)
    s = ball(p)
    s[(s[:, 0] > 0.3) & (s[:, 0] < 0.8), 1:] = [125.0, 0.0]
    assert judge(p, s, p.secs, camera=exposed())["fail"]["at_s"] == pytest.approx(0.3, abs=0.02)


def test_a_frame_without_the_ball_is_a_frame():
    """The ball was out of the view, not the camera gone."""
    p, s = at_the_rail()
    assert judge(p, blind(s, 8.6, 8.85), p.secs, camera=exposed())["fail"]["why"] == "rail"


@pytest.mark.parametrize("hz", [30.0, 51.0])
def test_a_run_that_passed_on_too_few_frames_has_passed(hz):
    p = program("G2", 0)
    assert judge(p, ball(p), p.secs, camera=exposed(hz=hz))["ok"]


@pytest.mark.parametrize(
    ("hole", "void"), [((6.1, 6.35), True), ((8.7, 8.95), True), ((5.6, 5.95), False), ((9.1, 9.35), False)]
)
def test_a_point_not_kept_is_the_cameras_only_from_its_order_to_the_next(hole, void):
    p = program("G2", 0)
    s = ball(p)
    s[(s[:, 0] > 7.9) & (s[:, 0] < 8.0), 1] += 12.0
    v = judge(p, s, p.secs, camera=exposed(hole))
    assert (v["void"] is not None) is void and (void or v["fail"]["at_s"] == 6.0), v


def test_a_run_that_missed_two_marks_fails_on_the_one_the_camera_saw():
    """A hole in the first one's stretch does not speak for the second."""
    p = program("G2", 0)
    s = ball(p)
    for at in (7.9, 16.9):
        s[(s[:, 0] > at) & (s[:, 0] < at + 0.1), 1] += 12.0
    both = (6.1, 6.35), (15.1, 15.45)
    assert judge(p, s, p.secs, camera=exposed())["fail"]["at_s"] == 6.0
    v = judge(p, s, p.secs, camera=exposed(both[0]))
    assert v["void"] is None and v["fail"]["at_s"] == 15.0
    v = judge(p, s, p.secs, camera=exposed(*both))
    assert "fail" not in v and v["void"].endswith("s to 6.4 s")


def test_a_ball_not_back_from_a_push_is_the_cameras_only_from_that_push_to_the_next_order():
    p = program("H4", 1)
    s, made = thrown(p)
    at, after = made[0][0], p.targets[1][0]
    s = np.where(s[:, :1] < after, thrown(p, back=1.7)[0], s)  # (late after the first push only)
    for hole, void in (
        ((at + 0.2, at + 0.45), True),
        ((after + 0.1, after + 0.4), False),
        ((at - 0.4, at - 0.1), False),
    ):
        v = judge(p, s, p.secs, pushed=made, camera=exposed(hole))
        assert (v["void"] is not None) is void and (void or v["fail"]["why"] == "away"), (hole, v)
    p = program(KICKED, 1)
    assert p.path is not None
    first, second = p.path.kicks[:2]
    s = knocked(p)
    s = np.where(s[:, :1] < second.at - second.over, knocked(p, back=1.8), s)
    for hole, void in (((first.at + 1.0, first.at + 1.3), True), ((second.at + 0.1, second.at + 0.4), False)):
        v = judge(p, s, p.secs, camera=exposed(hole))
        assert (v["void"] is not None) is void and (void or v["fail"]["why"] == "away"), (hole, v)


@pytest.mark.parametrize(("hole", "void"), [((11.2, 11.45), True), ((8.0, 8.3), False), ((12.3, 12.6), False)])
def test_a_ball_off_its_path_is_the_cameras_only_just_before_it_was_farthest(hole, void):
    p = program("F4", 0)
    s = along(p)
    s[(s[:, 0] > 12.0) & (s[:, 0] < 12.2), 1:] *= 1 - 50 / 60.0
    v = judge(p, s, p.secs, camera=exposed(hole))
    assert (v["void"] is not None) is void and (void or v["fail"]["why"] == "off"), v


def test_a_run_cut_short_is_void_but_a_contact_before_the_cut_is_a_failure():
    p = program("G5", 0)
    s = ball(p)
    v = judge(p, s, 9.0, ended="guard trip")
    assert v["void"] == "the run ended after 9.0 of its 24 s: guard trip" and "fail" not in v
    s[(s[:, 0] > 5.0) & (s[:, 0] < 5.2), 1:] = [125.0, 0.0]
    assert judge(p, s, 9.0, ended="guard trip")["fail"]["why"] == "rail"


def test_a_ball_that_never_came_to_rest_at_the_start_is_void():
    p = program("G1", 0)
    seen: list[Any] = [[0.1 * k, 35.0, 0.0] for k in range(100)]
    assert "within 10 s (last seen 35 mm out)" in judge(p, seen, 10.0, started=False)["void"]
    assert "never seen" in judge(p, [], 10.0, started=False)["void"]


def test_nothing_seen_at_all_is_void_and_no_error():
    v = judge(program("G1", 0), [], 24.0)
    assert not v["ok"] and v["void"] is not None and v["seen_pct"] == 0.0 and v["out_mm"] is None


def test_a_program_played_to_its_end_and_failed_is_not_void_for_what_came_after_it():
    """A drive that trips while the ball is put down: the run made no less of its program for it, and a void run is made again."""
    p = program("G1", 1)
    after = "because the machine left `on`: leg 2: stall trip (0x9D)"
    late = judge(p, ball(p, reach=2.5), p.secs, ended=after)
    assert late["void"] is None and not late["ok"] and late["fail"]["why"] == "late", late
    kept = judge(p, ball(p), p.secs, ended=after)
    assert not kept["ok"] and kept["void"] == f"the program was played, then the run ended: {after}"
    assert judge(p, ball(p), p.secs, ended="still rolling")[
        "ok"
    ]  # (put down on a plate it may roll off: the program was done)
    cut = judge(p, ball(p, reach=2.5), 9.0, ended=after)
    assert not cut["ok"] and cut["void"] == f"the run ended after 9.0 of its 24 s: {after}"
