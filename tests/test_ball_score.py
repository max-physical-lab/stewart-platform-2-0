"""A Balance trial's ball score (host/base/ballscore.py `ball_score`): the ball's distance from where it was to rest, from camera frames only."""

from __future__ import annotations

import json
from collections import deque
from types import SimpleNamespace

import numpy as np

from host.base import ballscore
from host.safety.ladder import BALL_MM
from host.safety.trialmeter import Meter, Trial
from host.session.modes import Balance
from hw.ball import BALLS
from hw.camera import Camera, Frame


def seen(r_of, times) -> list[list[float]]:
    return [[round(t, 4), r_of(t), 0.0] for t in times]


T = [0.05 * i for i in range(201)]  # 10 s of frames at 20 Hz


def test_reach_settle_and_held_of_a_ball_that_comes_in_and_stays():
    s = ballscore.ball_score(seen(lambda t: 50.0 if t < 2.0 else 10.0, T), 10.0, 20.0)
    assert (s["reach_s"], s["settle_s"], s["held_s"], s["final_mm"], s["unseen_s"]) == (2.0, 2.0, 8.0, 10.0, 0.0)
    assert s["ball_mm"]["max"] == 50.0 and s["samples"] == 201 and s["secs"] == 10.0 and s["tol"] == {"mm": 20.0}


def test_a_stretch_without_a_frame_breaks_the_hold_and_is_said():
    s = ballscore.ball_score(seen(lambda t: 10.0, [t for t in T if not 5.0 <= t < 8.0]), 10.0, 20.0)
    assert s["held_s"] == 4.95 and s["settle_s"] == 8.0 and s["unseen_s"] == 3.05 and s["reach_s"] == 0.0


def test_a_ball_unseen_or_out_at_the_end_has_not_settled():
    gone = ballscore.ball_score(seen(lambda t: 10.0, [t for t in T if t < 6.0]), 10.0, 20.0)
    assert gone["final_mm"] is None and gone["settle_s"] is None and gone["held_s"] == 5.95 and gone["unseen_s"] == 4.05
    out = ballscore.ball_score(seen(lambda t: 10.0 if t < 9.0 else 90.0, T), 10.0, 20.0)
    assert out["final_mm"] == 90.0 and out["settle_s"] is None and out["held_s"] == 8.95


def test_a_dropout_at_the_end_keeps_the_last_sighting_and_says_how_long_ago():
    s = ballscore.ball_score(seen(lambda t: 10.0, [t for t in T if t < 9.88]), 10.0, 20.0)
    assert s["final_mm"] == 10.0 and s["settle_s"] == 0.0 and s["last_seen_s"] == 0.15 and s["unseen_s"] == 0.15


def test_a_later_window_judges_its_own_frames_only():
    s = ballscore.ball_score(seen(lambda t: 90.0 if t < 5.0 else 10.0, T), 10.0, 20.0, start=5.0)
    assert (s["secs"], s["reach_s"], s["held_s"], s["ball_mm"]["max"]) == (5.0, 0.0, 5.0, 10.0)


def test_without_two_frames_nothing_is_measured():
    for off in ([], [[1.0, 0.0, 0.0]]):
        s = ballscore.ball_score(off, 10.0, 20.0)
        assert s["measured"] is False and s["why"]


def test_the_meters_record_gives_the_same_score_after_a_trip_through_a_file():
    m = Meter(Trial("balance", 0.25, 100.0, 12.0), np.zeros(6))
    for i in range(600):
        m.see(100.0 + i / 59.94, (30.0 * np.exp(-i / 100.0), 7.0 * np.sin(i / 9.0)))
    for i in range(100):
        m.see(110.5 - i / 10, None)  # (and frames the gate did not take, before and after the window's end)
    m.close(109.0)  # (stopped before its 12 s: the window ends there)
    ball = json.loads(json.dumps(m.ball()))
    assert ball["secs"] == 9.0 and len(ball["unread"]) == 100
    assert ball["score"] == ballscore.ball_score(
        ball["off"], ball["secs"], ball["score"]["tol"]["mm"], unread=ball["unread"]
    )


def test_a_ball_exactly_at_the_tolerance_is_inside_it():
    """`r <= tol`, the same edge as the plate's (tracking.arrived): a ball resting at tol mm is held, not out."""
    s = ballscore.ball_score([[0.0, 20.0, 0.0], [0.1, 20.0, 0.0], [0.2, 20.0, 0.0]], 0.2, 20.0)
    assert (s["reach_s"], s["settle_s"], s["held_s"]) == (0.0, 0.0, 0.2)
    out = ballscore.ball_score([[0.0, 20.001, 0.0], [0.1, 20.001, 0.0], [0.2, 20.001, 0.0]], 0.2, 20.0)
    assert (out["reach_s"], out["settle_s"], out["held_s"]) == (None, None, 0.0)


def test_a_ball_seen_and_not_taken_is_untracked_not_unseen():
    """#667: a frame the gate called "air" was counted as no sighting at all. It still breaks a hold: nothing is filled in."""
    taken = seen(lambda t: 10.0, [t for t in T if not 4.0 < t < 6.0])
    unread = [t for t in T if 4.0 < t < 6.0]
    s = ballscore.ball_score(taken, 10.0, 20.0, unread=unread)
    assert (s["unseen_s"], s["untracked_s"]) == (0.0, 2.0)
    assert (s["held_s"], s["samples"]) == (4.0, len(taken))
    half = ballscore.ball_score(
        taken, 10.0, 20.0, unread=[t for t in unread if t < 5.0]
    )  # (the second second: nothing saw it)
    assert (half["unseen_s"], half["untracked_s"]) == (1.05, 0.95)
    late = ballscore.ball_score(taken, 10.0, 20.0, start=6.0, unread=unread)  # (frames before the window are not in it)
    assert (late["unseen_s"], late["untracked_s"]) == (0.0, 0.0)
    after = ballscore.ball_score(
        [row for row in taken if row[0] < 4.0], 10.0, 20.0, unread=[12.0]
    )  # (nor one past the window's end)
    assert (after["unseen_s"], after["untracked_s"]) == (6.05, 0.0)


def test_the_meters_seen_share_is_of_the_sightings_taken():
    """The ladder's "seen after first sight" asks for a tracked ball: untaken frames do not count as sight of it."""
    m = Meter(Trial("balance", 0.25, 0.0, 10.0), np.zeros(6))
    for i in range(1001):
        m.see(i / 100, (0.0, 0.0) if i <= 500 else None)
    assert m.summary("done", 0.0)["seen_frac"] == 0.5 and m.ball()["score"]["untracked_s"] == 5.0


def test_a_balance_tells_the_meter_of_every_frame_and_of_a_sighting_its_gate_did_not_take(rig_json):
    cam, golf = Camera(rig_json), BALLS["golf"]
    bal = Balance(lambda t, est: np.zeros(6), golf.k, golf.radius_mm, cam, base=np.array([0.0, 0, 30, 0, 0, 0]))
    R, x = np.eye(3), cam.center + np.array([0.0, 0.0, 30.0])
    host = SimpleNamespace(setpoint=np.array([0.0, 0, 30, 0, 0, 0]), ticks=deque(), belief=lambda t: (R, x, 0.0))
    told: list = []
    bal.on_sight = lambda t, xy, goal, ball: told.append((round(t, 3), xy is not None, ball))
    bal.pose(0.0, host)
    for i, up in enumerate(
        [0.0] * 30 + [120.0, 0.0], start=1
    ):  # (resting, one frame high over the plate, resting again)
        p = x + np.array([20.0, -10.0, cam.plate_top + golf.radius_mm + up])
        bal.frame(
            Frame(i * 0.01, i * 0.01, cam.project(p, R), np.zeros(2), d_px=cam.diameter(p, R, golf.radius_mm)), host
        )
    bal.frame(Frame(0.33, 0.33, None, np.zeros(2)), host)  # (no ball in the frame)
    assert told[-4:] == [(0.3, True, True), (0.31, False, True), (0.32, True, True), (0.33, False, False)]
    host.belief, host.unposed = (
        lambda t: None,
        0,
    )  # (where the plate was then, nobody knows: the ball in it is not read)
    bal.frame(Frame(0.34, 0.34, cam.project(p, R), np.zeros(2)), host)
    assert told[-1] == (0.34, False, False) and len(told) == 34


def test_the_short_help_states_the_band_the_score_is_judged_in():
    assert f"within {BALL_MM:g} mm" in ballscore.BALL_SHORT


def test_the_balls_distance_does_not_share_the_plates_name():
    """#1155: `recorded.tracking.track_mm` is the plate's tracking error; the ball's distance, under the same name, was read as it by a cold agent."""
    got = ballscore.ball_score([(0.0, 30.0, 0.0), (0.1, 3.0, 4.0)], 0.2, 20.0)
    assert got["ball_mm"]["max"] == 30.0 and "track_mm" not in got
    assert ballscore.kept_ball({"track_mm": {"max": 9.0}, "held_s": 1.0}) == {"ball_mm": {"max": 9.0}, "held_s": 1.0}, (
        "a record kept before the rename"
    )
    assert ballscore.kept_ball(None) is None
