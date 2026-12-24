"""bench/ballrun.py: the test a tape is of, the pushes and goal steps of a run, and the video's clock."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from bench import ballplots
from bench.ballplots import Run, session
from bench.ballrun import (
    ball_frames,
    camera_tau,
    ended_at,
    goal_steps,
    goals_at,
    goals_of,
    lag,
    outside_force,
    placed,
    pooled,
    pushes,
    summary,
    judged,
    pushed,
)
from bench.ballvideo import clock_offset
from control.balltests import Program, program
from host.base.balljudge import judge
from host.tapes.runlog import RunLog


def test_a_push_is_a_rest_then_past_far_then_a_rest_and_the_start_is_none():
    t = np.arange(0.0, 6.0, 0.01)
    r = np.interp(
        t, [0, 1, 2, 2.2, 3, 4, 4.3, 4.6, 6], [60, 5, 5, 90, 5, 5, 25, 5, 5]
    )  # (the start at 60; a push to 90; a 25 mm wobble)
    ((i, k),) = pushes(t, r)
    assert 2.0 < t[i] < 2.2 and 2.7 < t[k] < 3.0


def test_the_video_is_joined_by_the_one_constant_and_another_run_is_refused():
    rng = np.random.default_rng(1)
    t = np.cumsum(rng.uniform(0.006, 0.010, 900))
    mono = 5000.0 + np.sort(
        np.concatenate([t, rng.uniform(t[0], t[-1], 300)])
    )  # (the video holds frames the ball head dropped)
    assert clock_offset(mono, t) == pytest.approx(5000.0, abs=1e-4)
    with pytest.raises(ValueError, match="not this tape's"):
        clock_offset(5000.0 + np.cumsum(rng.uniform(0.006, 0.010, 900)), t)


def kept(p: Program, sightings: np.ndarray, t0: float | None = 100.0, ended: str = "done") -> dict[str, Any]:
    """A tape's `meta.test` as the hub writes it: the run judged from what the hub saw."""
    verdict = judge(p, sightings, p.secs if ended == "done" else 3.0, started=t0 is not None, ended=ended)
    row = {"program": json.loads(json.dumps(p.to_dict())), "t0": t0, "start_s": 1.2, "ended": ended}
    return {**row, "plate": [[7.0, 11.9, 2.0]], "cap_deg": 12.0, "verdict": verdict}


def test_a_ball_tests_tape_is_judged_again_from_its_own_sightings_and_program():
    p = program("G4", 3)
    t = np.arange(0.0, p.secs, 0.01)
    home, off = np.zeros((len(t), 2)), np.column_stack([np.where(t > 7.2, 130.0, 0.0), np.zeros_like(t)])
    meta = kept(p, np.column_stack([t, home]))
    same = judged(meta, t + 100.0, home, 100.0)
    assert same["ok"] and same["said"] == same["hub_said"] == "G4 seed 3: passed" and same["start_s"] == 1.2
    other = judged(meta, t + 100.0, off, 100.0)  # (the camera read again says the ball was at the rail)
    assert not other["ok"] and other["fail"]["at_s"] == pytest.approx(7.21, abs=0.02)
    assert other["fail"]["tilt_deg"] == 11.9 and "at the rail" in other["said"] and other["hub_said"].endswith("passed")
    off[(t > 6.8) & (t < 7.1)] = np.nan  # (frames without the ball)
    blind = judged(meta, t + 100.0, off, 100.0)
    assert blind["fail"]["at_s"] == other["fail"]["at_s"] and blind["seen_pct"] < other["seen_pct"] == 100.0
    some = (t <= 6.8) | (t >= 7.1)  # (no frames at all)
    assert "frames in the 0.5 s to" in judged(meta, t[some] + 100.0, off[some], 100.0)["void"]


def test_the_pushes_a_test_made_are_read_from_its_tape():
    p = program("H2", 3)
    t = np.arange(0.0, p.secs, 0.01)
    xy = np.zeros((len(t), 2))
    made = [(when + 0.9, vx, vy) for when, vx, vy in p.pushes]
    for when, vx, vy in made:  # (through the centre as it is let go of, and back there 0.5 s later)
        s = t - when
        xy += np.outer(
            np.interp(s, [-0.9, 0.0, 0.25, 0.5], [-0.9, 0.0, 0.25, 0.0]) * ((s > -0.9) & (s < 0.5)), [vx, vy]
        )
    sightings = np.column_stack([t, xy])
    meta = {**kept(p, sightings), "pushed": [list(x) for x in made]}
    got = judged(meta, t + 100.0, xy, 100.0)
    assert got["ok"] and [round(x["mm_s"], -1) for x in got["pushes"]] == [100] * 4, got
    del meta["pushed"]
    assert "push 1 was not made" in judged(meta, t + 100.0, xy, 100.0)["void"]
    line = {"type": "log", "what": "push", "t": 3.0, "fields": {"vx": 30.0, "vy": -40.0}}
    assert pushed([line, {**line, "what": "target"}]) == [(3.0, 50.0)]


def test_a_path_is_what_the_ball_of_its_tape_was_asked(tmp_path: Path):
    p = program("F5", 3)
    assert p.path is not None
    t = np.arange(0.0, p.secs, 0.01)
    ball = p.path.at(t - 0.05)[0]
    ball[1200] += (0.0, 20.0)  # (one moment farther off than any other)
    meta = kept(p, np.column_stack([t, ball]))
    got = judged(meta, t + 100.0, ball, 100.0)
    assert got["ok"] and got["path"]["lag_ms"] == 50 and got["path"]["at_s"] == 12.0 and got["said"] == got["hub_said"]
    host = np.arange(98.0, 127.0, 0.01)  # (the start before the program, and the plate going level after it)
    goals = goals_of(meta, host, [])
    assert (
        np.allclose(goals, p.path.at(host - 100.0)[0])
        and not goals[host < 100.0].any()
        and not goals[host > 124.0].any()
    )
    assert not goals_of({**meta, "t0": None}, host, []).any(), "a path that never began asked nothing"
    home = goals_of(meta, host, [(110.0, 0.0, 0.0)])
    assert np.array_equal(home[host < 110.0], goals[host < 110.0]) and not home[host > 110.0].any(), (
        "taken home, it is off the path"
    )
    marks = [(103.0, 5.0, 6.0)]
    assert np.array_equal(goals_of(kept(program("G1", 0), np.zeros((9, 3))), host, marks), goals_at(host, marks))
    ballplots.followed(p.path.at(t - 0.05)[0], p.path.at(t)[0], tmp_path / "path.png")
    assert (tmp_path / "path.png").stat().st_size > 10_000
    all_of = pooled([{"test": got, "rail": got["rail"], "seen_pct": 100.0, "detector_jumps": 0}])
    assert all_of["tests"]["F5"]["path"]["lag_ms"] == {"median": 50.0, "max": 50} and all_of["precision"] == []


def test_the_levels_of_a_session_are_in_their_order_and_how_precise_f_was_is_one_figure():
    def one(name: str, rms: float) -> dict[str, Any]:
        path = {"rms_mm": rms, "max_mm": 9.0, "at_s": 1.0, "lag_ms": 30}
        rail = {"contacts": 0, "secs": 0.0}
        test = {"test": name, "void": None, "ok": True, "said": "", "path": path, "rail": rail}
        return {"test": test, "rail": rail, "seen_pct": 100.0, "detector_jumps": 0}

    out = pooled([one("F10", 6.0), one("F2", 3.0), one("F1", 1.0), one("F4", 7.0)])
    assert list(out["tests"]) == ["F1", "F2", "F4", "F10"]
    assert out["precision"][0] == {"under_mm": 5.0, "mm_s": 123, "at_least": False} and out["precision"][1]["at_least"]


def test_a_test_that_never_began_is_void_on_its_tape_too():
    p = program("G4", 3)
    t = np.arange(0.0, 3.0, 0.01)
    away = np.full((len(t), 2), 50.0)
    got = judged(kept(p, np.column_stack([t, away]), None, "stopped"), t + 90.0, away, 100.0)
    assert got["void"] == "the run ended before its start: stopped" and not got["ok"]


def test_the_ball_taken_home_at_the_end_is_known_from_the_put_down():
    line = {"type": "log", "what": "target", "t": 3.0, "fields": {"x": 0.0, "y": 0.0}}
    assert ended_at([line]) is None
    assert ended_at([line, {"type": "log", "what": "put_down", "t": 27.5, "fields": {}}]) == 27.5


def test_a_missed_frame_is_placed_across_a_short_gap_only_and_runs_pool_their_tests():
    t = np.array([0.0, 0.1, 0.2, 0.3, 2.0, 2.1])
    xy = np.array([[0.0, 0.0], [np.nan, np.nan], [20.0, 10.0], [np.nan, np.nan], [np.nan, np.nan], [0.0, 0.0]])
    got = placed(t, xy)
    assert got[1].tolist() == [10.0, 5.0] and not np.isfinite(got[3:5]).any()  # (the 1.9 s gap places nothing)
    run = {
        "rail": {"contacts": 1, "secs": 0.5},
        "seen_pct": 90.0,
        "detector_jumps": 1,
    }
    verdicts: list[dict[str, Any]] = [
        {"test": "G4", "ok": True, "void": None, "said": "G4 seed 0: passed"},
        {"test": "G4", "ok": False, "void": None, "fail": {}, "said": "G4 seed 1: at the rail"},
        {"test": "G4", "ok": False, "void": "blind", "said": "G4 seed 2: void, blind"},
        {"test": "G3", "ok": True, "void": None, "said": "G3 seed 0: passed"},
    ]
    both = pooled([run, *({**run, "test": v} for v in verdicts)])
    assert both["detector_jumps"] == 5 and both["rail"] == {"runs": 5, "contacts": 5, "secs": 2.5}
    assert both["tests"] == {
        "G3": {"runs": 1, "passed": 1, "void": 0, "failed": []},
        "G4": {"runs": 3, "passed": 1, "void": 1, "failed": ["G4 seed 1: at the rail"]},
    }


def test_a_goal_step_is_no_push_and_distances_are_from_the_target_in_force():
    t = np.arange(0.0, 12.0, 0.01)
    x = np.interp(
        t, [0, 4, 4.8, 8, 8.2, 9, 12], [0, 0, 100, 100, 180, 100, 100]
    )  # (a step to 100 mm at 4 s, a push to 180 at 8 s)
    off = np.stack([x, np.zeros_like(x)], 1) - goals_at(t, [(4.0, 100.0, 0.0)])
    got = summary(t, off, np.zeros((len(t), 6)), [4.0])
    (push,) = got["pushes"]
    assert push["peak_mm"] == 80 and 8.0 < push["t_s"] < 8.2 and push["back_s"] is not None
    assert got["detector_jumps"] == 0  # (the offset jumps 100 mm in one frame with the target; the ball did not)


def test_a_run_whose_camera_never_saw_the_ball_still_gives_its_report_and_figures(tmp_path: Path):
    t, xy = 50.0 + np.arange(100) * 0.01, np.full((100, 2), np.nan)
    marks = [(50.2, 50.0, 0.0), (50.6, 0.0, 0.0)]
    doc = summary(t, xy - goals_at(t, marks), np.zeros((100, 6)), [0.2, 0.6])
    assert (doc["secs"], doc["seen_pct"], doc["start_r_mm"], doc["max_tilt_deg"]) == (0.99, 0.0, None, 0.0)
    assert (doc["pushes"], doc["quiet"], doc["centred_after_s"]) == ([], {}, None)
    assert goal_steps(t, xy, marks, np.empty(0))["n"] == 0
    unseen = Run("bal-x-hold-1", 50.0, np.empty(0), np.empty(0), doc)
    seen = Run("bal-x-hold-2", 60.0, np.arange(3.0), np.zeros(3), doc)
    session([seen, unseen], False, tmp_path / "session.png")
    assert (tmp_path / "session.png").stat().st_size > 0


def test_only_a_velocity_change_the_plate_could_not_give_is_an_outside_force():
    t = np.arange(0.0, 2.4, 0.01)
    flat = np.zeros((len(t), 6))
    finger = np.stack([np.clip(300.0 * (t - 2.0), 0, 90), np.zeros_like(t)], 1)  # (still, then 0.3 m/s at once)
    hit = outside_force(t, finger, flat)
    assert len(hit) and abs(hit[0] - 2.0) < 0.15  # (the line after sees it up to KICK_S early)
    assert not len(outside_force(t, finger, flat, reach_mm=-1.0))  # (at the rim it is the rim)
    step = np.stack(
        [np.where(t < 1.5, 0.0, 4.0), np.zeros_like(t)], 1
    )  # (the detector's centre steps 4 mm: nothing rolls)
    assert not len(outside_force(t, step, flat))
    roll = np.stack([np.where(t < 2.0, 0.0, 400.0 * (t - 2.0) ** 2), np.zeros_like(t)], 1)  # (0.8 m/s2)
    tilted = np.zeros((len(t), 6))
    tilted[:, 3] = 10.0  # deg: enough for 1.2 m/s2
    assert not len(outside_force(t, roll, tilted))


def test_a_step_starts_at_the_moves_own_time_so_no_frame_of_the_next_target_falls_in_it():
    t = np.arange(600) / 60.0 + 100.0
    marks = [(102.0049, 50.0, 0.0), (106.0161, -50.0, 0.0)]
    steps = goal_steps(t, goals_at(t - 0.5, marks), marks, np.empty(0))["each"]
    assert [s["t_s"] for s in steps] == pytest.approx([m[0] - t[0] for m in marks], abs=1e-9)
    ts, goal = t - t[0], goals_at(t, marks)
    first = (ts >= steps[0]["t_s"]) & (ts < steps[1]["t_s"])
    assert (goal[first] == marks[0][1:]).all()


def test_a_simulated_tape_without_camd_meta_keeps_every_frame_and_a_real_one_drops_the_board_streams_empties():
    assert camera_tau({"meta": {"camera": {"source": "simulated", "model": "cad", "frames": 1734}}}) is None
    assert camera_tau({"meta": {"rate": 200.0}}) is None
    assert camera_tau({"meta": {"camera": {"source": "camd", "tau_s": 0.05, "tau_sd_s": None}}}) == 0.05
    run = cast(
        RunLog,
        SimpleNamespace(
            frame_t=np.array([1.05, 2.05, 3.01]), frame_truth_t=[1.0, 2.0, 3.0], frame_px=[(1.0, 2.0), None, None]
        ),
    )
    assert ball_frames(run, None).tolist() == [0, 1, 2]
    assert ball_frames(run, 0.05).tolist() == [0, 2]  # frame 1: an empty detection exactly τ late, the board stream's


def _aged(ages: Any) -> RunLog:
    """What `lag` reads of a run: 200 Hz ticks from host time 50 s."""
    return cast(RunLog, SimpleNamespace(tick_t=50.0 + np.arange(1000) * 0.005, aim_age_ms=ages))


def test_the_lag_is_the_age_of_the_command_followed_between_the_first_and_last_frame_against_the_laws_bound():
    ages = np.full(1000, 8.0)
    ages[:100] = np.nan  # (0.5 s before a stream was followed)
    ages[200:240], ages[300:500] = 200.0, 500.0  # 0.2 s and 1 s past the bound
    ages[900:] = 3000.0  # after the last frame
    line, doc = lag(_aged(ages), {"max_command_age_ms": 116.0}, 50.0, 54.0)
    assert (
        line is not None
        and line.allowed == 116.0
        and line.t[0] == pytest.approx(0.5)
        and line.t[-1] == pytest.approx(4.0)
    )
    assert doc == {
        "median_ms": 8.0,
        "p95_ms": 500.0,
        "max_ms": 500.0,
        "allowed_ms": 116.0,
        "over_s": pytest.approx(1.2, abs=0.02),
        "over_longest_s": pytest.approx(1.0, abs=0.02),
    }


def test_a_tape_that_kept_no_age_says_none_and_a_law_that_kept_no_bound_is_measured_against_none():
    law = {"max_command_age_ms": 116.0}
    assert lag(_aged(None), law, 50.0, 54.0) == (None, None)
    assert lag(_aged(np.full(1000, np.nan)), law, 50.0, 54.0) == (None, None)
    _, doc = lag(_aged(np.full(1000, 8.0)), {}, 50.0, 54.0)
    assert doc == {"median_ms": 8.0, "p95_ms": 8.0, "max_ms": 8.0, "allowed_ms": None}
    _, fresh = lag(_aged(np.full(1000, 8.0)), law, 50.0, 54.0)
    assert fresh is not None and (fresh["over_s"], fresh["over_longest_s"]) == (0.0, 0.0)


def test_the_lags_axis_is_the_measured_lags_and_the_limit_is_on_it_once_the_lag_came_near():
    assert ballplots.lag_scale(26.0, 126.0) == (pytest.approx(36.4), False)  # a healthy run fills its panel
    assert ballplots.lag_scale(26.0, None) == (pytest.approx(36.4), False)
    assert ballplots.lag_scale(0.0, 126.0) == (pytest.approx(7.0), False)
    assert ballplots.lag_scale(70.0, 126.0) == (pytest.approx(176.4), True)
    assert ballplots.lag_scale(500.0, 126.0) == (pytest.approx(700.0), True)


def test_the_lags_line_is_the_oldest_age_of_each_tenth_of_a_second_and_loses_no_peak():
    t = np.arange(0, 800) * 0.00125
    ms = np.tile(np.arange(8) * 1.25, 100)  # a command every 10 ms
    ms[403] = 26.0
    keep = (t < 0.6) | (t >= 0.8)  # (0.2 s of which the tape kept no age)
    at, old = ballplots.oldest(t[keep], ms[keep])
    assert old.tolist() == pytest.approx([8.75, 8.75, 8.75, 8.75, 8.75, 26.0, 8.75, 8.75])
    assert at[5] == t[403] and np.floor(at / 0.1).tolist() == [0, 1, 2, 3, 4, 5, 8, 9]
