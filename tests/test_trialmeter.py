"""host/safety/trialmeter.py: a trial's samples summarised and judged by its stage's checks. Pure: synthetic samples, no clock."""

import math
from typing import Any

import numpy as np
import pytest

from control.balltests import START_S, program
from host.safety.ladder import Ladder
from host.safety.trialmeter import TRIAL_MAX_S, Meter, Trial, judge, verdict


def trial(stage="S1", mode="balance", secs=12.0, scale=0.25):
    return Trial(mode=mode, stage=stage, scale=scale, t0=0.0, secs=secs)


def run(tr, pose=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), n=120):
    """n samples across the trial, a constant pose."""
    m = Meter(tr, np.zeros(6))
    for i in range(n):
        m.sample(i * tr.secs / n, pose)
    return m


def test_a_steady_balance_passes_s1(tmp_path):
    tr = trial()
    m = run(tr, pose=(0.2, -0.3, 0.0, 0.1, -0.1, 0.0))
    ok, checks = verdict("S1", m.summary("done", 0.0))
    assert ok and all(c.ok for c in checks)


def test_a_tilt_over_0_3_deg_fails_s1_on_roll_pitch():
    m = run(trial(), pose=(0.0, 0.0, 0.0, 0.5, 0.0, 0.0))
    ok, checks = verdict("S1", m.summary("done", 0.0))
    assert not ok and [c.name for c in checks if not c.ok] == ["roll, pitch"]


def test_a_trial_that_was_stopped_fails_even_on_a_good_pose():
    ok, _ = verdict("S1", run(trial()).summary("stop", 0.0))
    assert not ok


def test_the_first_half_is_not_judged_for_the_pose():
    m = Meter(trial(), np.zeros(6))
    m.sample(0.5, (50.0, 0.0, 0.0, 0.0, 0.0, 0.0))  # before the second half (6 s of 12)
    m.sample(7.0, (0.4, 0.0, 0.0, 0.0, 0.0, 0.0))
    assert m.summary("done", 0.0)["dev_mm"] == pytest.approx(0.4)


def test_a_non_finite_pose_fails_everything():
    m = run(trial(), pose=(math.nan, 0, 0, 0, 0, 0))
    assert not verdict("S1", m.summary("done", 0.0))[0]


def test_overrun_and_too_short_fail_s1():
    assert not verdict("S1", run(trial(secs=12.0)).summary("done", 0.01))[0]
    assert not verdict("S1", run(trial(secs=8.0)).summary("done", 0.0))[0]


def s2_run(off, tilt: float = 0.0) -> list[str]:
    """A 12 s S2 trial sampled every 0.1 s (a camera frame each time too), the plate tilted `tilt` deg, the ball at `off(t)` (mm from its
    target; None: unseen). -> the failed checks' names."""
    m = Meter(trial("S2", secs=12.0), np.zeros(6))
    for i in range(120):
        t = i * 0.1
        seen = off(t)
        m.sample(t, (0, 0, 0, tilt, 0, 0))
        if seen is not None:
            m.see(t, seen)
    return [c.name for c in verdict("S2", m.summary("done", 0.0))[1] if not c.ok]


HELD = "ball held, 2nd half only: the pass mark (report score.held_s, the whole trial)"  # (the name says which hold it is: #667)


def test_s2_is_judged_by_the_ball_not_the_plate():
    near, far = (10.0, 0.0), (30.0, 0.0)
    assert s2_run(lambda t: near, tilt=3.0) == []  # a tilt holding the ball (a base not level) is no failure
    assert s2_run(lambda t: (90.0, 0.0) if t < 6.0 else near) == []  # where the ball started is not judged
    assert s2_run(lambda t: far) == [HELD]
    assert s2_run(lambda t: near if t < 6.0 else far) == [HELD]  # held only before the second half


def test_s2s_limits_hold_at_the_limit_and_fail_just_past_it():
    """#643: the ball exactly S2_BALL_MM from its target is held (<=), a hair past is not; held exactly S2_HOLD_S passes (>=), a hair under fails."""
    from host.safety import ladder

    assert s2_run(lambda t: (ladder.S2_BALL_MM, 0.0)) == []
    assert s2_run(lambda t: (ladder.S2_BALL_MM + 0.01, 0.0)) == [HELD]
    m = Meter(trial("S2", secs=12.0), np.zeros(6))
    m.see(0.1, (0.0, 0.0))
    summary = m.summary("done", 0.0)
    held = [c.ok for c in ladder.s2_checks({**summary, "held_s": ladder.S2_HOLD_S}) if c.name == HELD]
    short = [c.ok for c in ladder.s2_checks({**summary, "held_s": ladder.S2_HOLD_S - 0.001}) if c.name == HELD]
    assert held == [True] and short == [False]


def test_s2_takes_a_push_and_a_covering_hand_that_leave_the_ball_held_on_end():
    """#603: the ball held 3 s on end between a push out to 120 mm and a moment unseen (REAL 12-12: the estimate ran to 168 mm)."""
    near = (5.0, 0.0)
    assert s2_run(lambda t: (120.0, 0.0) if 6.0 <= t < 7.5 else None if 11.0 <= t < 11.5 else near) == []
    assert s2_run(lambda t: (120.0, 0.0) if 8.0 <= t < 9.0 or 11.0 <= t else near) == [HELD]  # never 3 s on end
    assert s2_run(lambda t: None if 8.0 <= t < 9.0 or 11.0 <= t else near) == [HELD]  # an unseen ball is not held


def test_s2_without_a_sighting_fails_on_the_ball():
    m = Meter(trial("S2"), np.zeros(6))
    failed = [c.name for c in verdict("S2", m.summary("done", 0.0))[1] if not c.ok]
    assert {"seen after first sight", HELD} <= set(failed)


def test_s2_counts_a_lost_reset_after_the_first_sight():
    m = Meter(trial("S2"), np.zeros(6))
    m.see(1.0, (0.0, 0.0))
    m.sample(1.1, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 1


def test_a_sighting_before_the_trial_is_no_first_sight_for_a_lost_reset():
    """seen_frac counts from the first sighting inside the trial (t >= 0); the reset count must start at the same one."""
    m = Meter(Trial("balance", "S2", 0.25, 100.0, 12.0), np.zeros(6))
    m.see(99.97, (0.0, 0.0))  # (the settling before t0)
    m.sample(100.05, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 0 and m.summary("done", 0.0)["seen_frac"] == 0.0


def test_a_trial_is_bounded_and_its_stage_is_known():
    with pytest.raises(ValueError, match="secs"):
        Trial("balance", "S1", 0.25, 0.0, TRIAL_MAX_S + 1)
    with pytest.raises(ValueError, match="stage"):
        Trial("balance", "S9", 0.25, 0.0, 10.0)


def test_judge_writes_the_evidence_a_ladder_keeps(tmp_path):
    tr = trial()
    m = run(tr, pose=(0.1, 0.0, 0.0, 0.0, 0.0, 0.0))
    evid = judge(tr, m.summary("done", 0.0), machine="real", sig="abc", run="run-1", at=None)
    assert evid.ok and evid.stage == "S1" and evid.run == "run-1" and evid.checks
    Ladder(tmp_path / "l.json", "real").add(evid)
    assert Ladder(tmp_path / "l.json", "real").passed("S1", "abc")


def test_the_ball_seen_is_the_frames_coverage_not_when_a_tick_looked():
    """#652: with the frames 120 ms old when a tick looked (an emulated camera behind the link clock), every watchdog sample read
    "unseen" and the trial failed with the ball held throughout. The share is the frames' own coverage."""
    m = Meter(trial("S2", secs=10.0), np.zeros(6))
    m.see(-0.05, (0.0, 0.0))  # (exposed before the trial began: not where the window starts)
    for k in range(1, 1000):  # a frame every 10 ms, none from 4 to 6 s
        if not 400 <= k < 600:
            m.see(k * 0.01, (0.0, 0.0))
    assert m.summary("done", 0.0)["seen_frac"] == pytest.approx(1 - 2.01 / 9.99, abs=1e-3)


def test_a_ball_tests_clock_and_meter_begin_when_the_ball_has_come_to_rest():
    p = program("G4", 0)
    tr = Trial("balance", "S2", 1.0, 50.0, START_S, "t", test=p)
    assert not tr.over(50.0 + START_S - 0.01) and tr.over(50.0 + START_S)
    begun = tr.begin(53.25)
    assert (begun.t0, begun.secs, begun.start_s, begun.test, begun.record) == (53.25, p.secs, 3.25, p, "t")
    assert not begun.over(53.25 + p.secs - 0.01) and begun.over(53.25 + p.secs)


def test_a_ball_tests_record_has_what_was_asked_what_was_seen_and_the_verdict():
    p = program("G4", 0)
    m = Meter(Trial("balance", "S2", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6), 12.0)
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
        m = Meter(Trial("balance", "S2", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6), 12.0, fps)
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
    m = Meter(Trial("balance", "S2", 1.0, 50.0, START_S, test=p).begin(52.0), np.zeros(6))
    for t in np.arange(0.0, p.secs, 0.05):
        m.see(52.0 + t, (0.0, 0.0))
    m.push(52.0 + 1.85, (150.0, 0.0))
    got = m.tested("done")
    assert got is not None and got["pushed"] == [(1.85, 150.0, 0.0)]
    assert got["verdict"]["void"] == "push 1 gave the ball 0 mm/s of the 150 asked: too slow"


def test_a_ball_test_that_never_began_says_so_and_a_plain_trial_is_no_test():
    m = Meter(Trial("balance", "S2", 1.0, 50.0, START_S, test=program("G4", 0)), np.zeros(6))
    m.see(51.0, (70.0, 0.0))
    got = m.tested("done")
    assert got is not None and got["t0"] is None and "did not come to rest at the start" in got["verdict"]["void"]
    assert Meter(trial(), np.zeros(6)).tested("done") is None
