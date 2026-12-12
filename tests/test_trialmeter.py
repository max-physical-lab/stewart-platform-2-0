"""host/safety/trialmeter.py: a trial's samples summarised and judged by its stage's checks. Pure: synthetic samples, no clock."""

import math

import numpy as np
import pytest

from host.safety.ladder import Ladder
from host.safety.trialmeter import TRIAL_MAX_S, Meter, Trial, judge, verdict


def trial(stage="S1", mode="balance", secs=12.0, tier="bring-up", scale=0.25):
    return Trial(mode=mode, stage=stage, tier=tier, scale=scale, t0=0.0, secs=secs)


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


HELD = "ball held at its target (second half)"  # (not result.score.held_s, which is over the whole trial: #667)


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
    m = Meter(Trial("balance", "S2", "bring-up", 0.25, 100.0, 12.0), np.zeros(6))
    m.see(99.97, (0.0, 0.0))  # (the settling before t0)
    m.sample(100.05, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 0 and m.summary("done", 0.0)["seen_frac"] == 0.0


def test_a_trial_is_bounded_and_its_stage_is_known():
    with pytest.raises(ValueError, match="secs"):
        Trial("balance", "S1", "bring-up", 0.25, 0.0, TRIAL_MAX_S + 1)
    with pytest.raises(ValueError, match="stage"):
        Trial("balance", "S9", "bring-up", 0.25, 0.0, 10.0)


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
