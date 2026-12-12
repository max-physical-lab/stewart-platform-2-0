"""A Balance trial's ball score (host/base/tracking.py `ball_score`): the ball's distance from where it was to rest, from camera frames only."""

from __future__ import annotations

import json

import numpy as np

from host.base import tracking
from host.safety.trialmeter import Meter, Trial


def seen(r_of, times) -> list[list[float]]:
    return [[round(t, 4), r_of(t), 0.0] for t in times]


T = [0.05 * i for i in range(201)]  # 10 s of frames at 20 Hz


def test_reach_settle_and_held_of_a_ball_that_comes_in_and_stays():
    s = tracking.ball_score(seen(lambda t: 50.0 if t < 2.0 else 10.0, T), 10.0, 20.0)
    assert (s["reach_s"], s["settle_s"], s["held_s"], s["final_mm"], s["unseen_s"]) == (2.0, 2.0, 8.0, 10.0, 0.0)
    assert s["track_mm"]["max"] == 50.0 and s["samples"] == 201 and s["secs"] == 10.0 and s["tol"] == {"mm": 20.0}


def test_a_stretch_without_a_frame_breaks_the_hold_and_is_said():
    s = tracking.ball_score(seen(lambda t: 10.0, [t for t in T if not 5.0 <= t < 8.0]), 10.0, 20.0)
    assert s["held_s"] == 4.95 and s["settle_s"] == 8.0 and s["unseen_s"] == 3.05 and s["reach_s"] == 0.0


def test_a_ball_unseen_or_out_at_the_end_has_not_settled():
    gone = tracking.ball_score(seen(lambda t: 10.0, [t for t in T if t < 6.0]), 10.0, 20.0)
    assert gone["final_mm"] is None and gone["settle_s"] is None and gone["held_s"] == 5.95 and gone["unseen_s"] == 4.05
    out = tracking.ball_score(seen(lambda t: 10.0 if t < 9.0 else 90.0, T), 10.0, 20.0)
    assert out["final_mm"] == 90.0 and out["settle_s"] is None and out["held_s"] == 8.95


def test_a_dropout_at_the_end_keeps_the_last_sighting_and_says_how_long_ago():
    s = tracking.ball_score(seen(lambda t: 10.0, [t for t in T if t < 9.88]), 10.0, 20.0)
    assert s["final_mm"] == 10.0 and s["settle_s"] == 0.0 and s["last_seen_s"] == 0.15 and s["unseen_s"] == 0.15


def test_a_later_window_judges_its_own_frames_only():
    s = tracking.ball_score(seen(lambda t: 90.0 if t < 5.0 else 10.0, T), 10.0, 20.0, start=5.0)
    assert (s["secs"], s["reach_s"], s["held_s"], s["track_mm"]["max"]) == (5.0, 0.0, 5.0, 10.0)


def test_without_two_frames_nothing_is_measured():
    for off in ([], [[1.0, 0.0, 0.0]]):
        s = tracking.ball_score(off, 10.0, 20.0)
        assert s["measured"] is False and s["why"]


def test_the_meters_record_gives_the_same_score_after_a_trip_through_a_file():
    m = Meter(Trial("balance", "S2", "bring-up", 0.25, 100.0, 12.0), np.zeros(6))
    for i in range(600):
        m.see(100.0 + i / 59.94, (30.0 * np.exp(-i / 100.0), 7.0 * np.sin(i / 9.0)))
    m.close(109.0)  # (stopped before its 12 s: the window ends there)
    ball = json.loads(json.dumps(m.ball()))
    assert ball["secs"] == 9.0 and ball["score"] == tracking.ball_score(ball["off"], ball["secs"], ball["score"]["tol"]["mm"])


def test_a_ball_exactly_at_the_tolerance_is_inside_it():
    """`r <= tol`, the same edge as the plate's (tracking.arrived): a ball resting at tol mm is held, not out."""
    s = tracking.ball_score([[0.0, 20.0, 0.0], [0.1, 20.0, 0.0], [0.2, 20.0, 0.0]], 0.2, 20.0)
    assert (s["reach_s"], s["settle_s"], s["held_s"]) == (0.0, 0.0, 0.2)
    out = tracking.ball_score([[0.0, 20.001, 0.0], [0.1, 20.001, 0.0], [0.2, 20.001, 0.0]], 0.2, 20.0)
    assert (out["reach_s"], out["settle_s"], out["held_s"]) == (None, None, 0.0)
