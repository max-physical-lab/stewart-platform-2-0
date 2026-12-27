"""host/safety/trialmeter.py: a trial's samples summarised and judged by its checks. Pure: synthetic samples, no clock."""

import math
from typing import Any

import numpy as np
import pytest

from control.balltests import START_S, program
from host.safety.trialmeter import TRIAL_MAX_S, Meter, Trial, verdict


def trial(secs=12.0):
    return Trial("balance", 0.25, 0.0, secs)


def test_a_trial_stopped_late_or_too_short_fails_with_its_ball_held_throughout():
    def ok(secs, ended="done", overrun=0.0):
        m = Meter(trial(secs), np.zeros(6))
        for t in np.arange(0.0, secs, 0.05):
            m.see(t, (0.0, 0.0))
        return verdict(m.summary(ended, overrun))[0]

    assert ok(12.0) and ok(10.0)
    assert not ok(12.0, ended="stop") and not ok(12.0, overrun=0.01) and not ok(9.5)


def failed(off, tilt: float = 0.0) -> list[str]:
    """A 12 s trial sampled every 0.1 s (a camera frame each time too), the plate tilted `tilt` deg, the ball at `off(t)` (mm from its
    target; None: unseen). -> the failed checks' names."""
    m = Meter(trial(secs=12.0), np.zeros(6))
    for i in range(120):
        t = i * 0.1
        seen = off(t)
        m.sample(t, (0, 0, 0, tilt, 0, 0))
        if seen is not None:
            m.see(t, seen)
    return [c.name for c in verdict(m.summary("done", 0.0))[1] if not c.ok]


HELD = "ball held, 2nd half only: the pass mark (report score.held_s, the whole trial)"  # (the name says which hold it is: #667)


def test_a_trial_is_judged_by_the_ball_not_the_plate():
    near, far = (10.0, 0.0), (30.0, 0.0)
    assert failed(lambda t: near, tilt=3.0) == []  # a tilt holding the ball (a base not level) is no failure
    assert failed(lambda t: (90.0, 0.0) if t < 6.0 else near) == []  # where the ball started is not judged
    assert failed(lambda t: far) == [HELD]
    assert failed(lambda t: near if t < 6.0 else far) == [HELD]  # held only before the second half


def test_the_balls_limits_hold_at_the_limit_and_fail_just_past_it():
    """#643: the ball exactly BALL_MM from its target is held (<=), a hair past is not; held exactly HOLD_S passes (>=), a hair under fails."""
    from host.safety import ladder

    assert failed(lambda t: (ladder.BALL_MM, 0.0)) == []
    assert failed(lambda t: (ladder.BALL_MM + 0.01, 0.0)) == [HELD]
    m = Meter(trial(secs=12.0), np.zeros(6))
    m.see(0.1, (0.0, 0.0))
    summary = m.summary("done", 0.0)
    held = [c.ok for c in ladder.checks({**summary, "held_s": ladder.HOLD_S}) if c.name == HELD]
    short = [c.ok for c in ladder.checks({**summary, "held_s": ladder.HOLD_S - 0.001}) if c.name == HELD]
    assert held == [True] and short == [False]


def test_a_trial_takes_a_push_and_a_covering_hand_that_leave_the_ball_held_on_end():
    """#603: the ball held 3 s on end between a push out to 120 mm and a moment unseen (REAL 12-12: the estimate ran to 168 mm)."""
    near = (5.0, 0.0)
    assert failed(lambda t: (120.0, 0.0) if 6.0 <= t < 7.5 else None if 11.0 <= t < 11.5 else near) == []
    assert failed(lambda t: (120.0, 0.0) if 8.0 <= t < 9.0 or 11.0 <= t else near) == [HELD]  # never 3 s on end
    assert failed(lambda t: None if 8.0 <= t < 9.0 or 11.0 <= t else near) == [HELD]  # an unseen ball is not held


def test_a_trial_without_a_sighting_fails_on_the_ball():
    m = Meter(trial(), np.zeros(6))
    failed = [c.name for c in verdict(m.summary("done", 0.0))[1] if not c.ok]
    assert {"seen after first sight", HELD} <= set(failed)


def test_a_trial_counts_a_lost_reset_after_the_first_sight():
    m = Meter(trial(), np.zeros(6))
    m.see(1.0, (0.0, 0.0))
    m.sample(1.1, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 1


def test_a_sighting_before_the_trial_is_no_first_sight_for_a_lost_reset():
    """seen_frac counts from the first sighting inside the trial (t >= 0); the reset count must start at the same one."""
    m = Meter(Trial("balance", 0.25, 100.0, 12.0), np.zeros(6))
    m.see(99.97, (0.0, 0.0))  # (the settling before t0)
    m.sample(100.05, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 0 and m.summary("done", 0.0)["seen_frac"] == 0.0


def test_a_trial_is_bounded():
    with pytest.raises(ValueError, match="secs"):
        trial(TRIAL_MAX_S + 1)


def test_the_ball_seen_is_the_frames_coverage_not_when_a_tick_looked():
    """#652: with the frames 120 ms old when a tick looked (an emulated camera behind the link clock), every watchdog sample read
    "unseen" and the trial failed with the ball held throughout. The share is the frames' own coverage."""
    m = Meter(trial(secs=10.0), np.zeros(6))
    m.see(-0.05, (0.0, 0.0))  # (exposed before the trial began: not where the window starts)
    for k in range(1, 1000):  # a frame every 10 ms, none from 4 to 6 s
        if not 400 <= k < 600:
            m.see(k * 0.01, (0.0, 0.0))
    assert m.summary("done", 0.0)["seen_frac"] == pytest.approx(1 - 2.01 / 9.99, abs=1e-3)


def test_a_ball_tests_clock_and_meter_begin_when_the_ball_has_come_to_rest():
    p = program("G4", 0)
    tr = Trial("balance", 1.0, 50.0, START_S, "t", test=p)
    assert not tr.over(50.0 + START_S - 0.01) and tr.over(50.0 + START_S)
    begun = tr.begin(53.25, 1.25)  # (1.25 s of it was the way home, which is no settling)
    assert (begun.t0, begun.secs, begun.start_s, begun.test, begun.record) == (53.25, p.secs, 2.0, p, "t")
    assert not begun.over(53.25 + p.secs - 0.01) and begun.over(53.25 + p.secs)


def test_a_ball_tests_record_has_what_was_asked_what_was_seen_and_the_verdict():
    p = program("G4", 0)
    m = Meter(Trial("balance", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6), 12.0)
    for t in np.arange(0.0, p.secs, 0.05):
        m.see(52.0 + t, (3.0, 4.0), (0.0, 0.0))
        m.sample(52.0 + t, (0, 0, 0, 1.0, 0, 0), asked=(0, 0, 0, 3.0, 4.0, 0))
    got = m.tested("done")
    assert got is not None and got["verdict"]["ok"] and got["verdict"]["out_mm"] == 5.0
    assert (got["t0"], got["start_s"], got["cap_deg"], got["program"]) == (52.0, 2.0, 12.0, p.to_dict())
    assert got["plate"][0] == (0.0, 5.0, pytest.approx(math.hypot(2.0, 4.0), abs=0.01))
    m.close(60.0)
    m.close(65.0)  # (the ball put down since: not the run's)
    cut = m.tested("stopped")
    assert cut is not None and cut["verdict"]["void"] == "the run ended after 8.0 of its 24 s: stopped"


def test_a_ball_test_that_failed_on_too_few_of_the_cameras_frames_is_void():
    """Every frame counts, one without a ball and one the gate did not take too; without the camera's rate none does."""
    p = program("G4", 0)

    def got(fps: float | None, every: int) -> dict[str, Any]:
        m = Meter(Trial("balance", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6), 12.0, fps)
        for k in range(24 * 120):
            if k % every == 0:
                t = k / 120
                read = not 6.7 < t < 6.85  # (0.15 s without a ball, then as long with one the gate does not take)
                m.see(52.0 + t, None if 6.7 < t < 7.0 else (125.0 if t >= 7.0 else 0.0, 0.0), ball=read)
        assert m.unread and all(6.85 <= at < 7.0 for at in m.unread)
        kept = m.tested("done")
        assert kept is not None
        return kept["verdict"]

    assert got(120.0, 1)["fail"]["why"] == got(60.0, 2)["fail"]["why"] == got(None, 2)["fail"]["why"] == "rail"
    assert "of 60 frames" in got(120.0, 2)["void"]


def test_a_push_is_kept_on_the_tests_clock_and_judged():
    p = program("H3", 0)
    m = Meter(Trial("balance", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6))
    for t in np.arange(0.0, p.secs, 0.05):
        m.see(52.0 + t, (0.0, 0.0))
    m.push(52.0 + 1.85, (150.0, 0.0))
    got = m.tested("done")
    assert got is not None and got["pushed"] == [(1.85, 150.0, 0.0)]
    assert got["verdict"]["void"] == "push 1 gave the ball 0 mm/s of the 150 asked: too slow"


def test_a_ball_test_that_never_began_says_so_and_a_plain_trial_is_no_test():
    m = Meter(Trial("balance", 1.0, 50.0, START_S, test=program("G4", 0)), np.zeros(6))
    m.see(51.0, (70.0, 0.0))
    got = m.tested("done")
    assert got is not None and got["t0"] is None and "did not come to rest at the start" in got["verdict"]["void"]
    assert Meter(trial(), np.zeros(6)).tested("done") is None
