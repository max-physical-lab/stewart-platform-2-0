"""host/base/balljudge.py: the verdict on a ball test's run, from what the camera saw. Synthetic balls: each goes to every point told on a straight line
in `reach` s and stays there."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest

from control.balltests import Program, program
from host.base.balljudge import judge, said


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
