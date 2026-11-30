"""host/safety/trialmeter.py: a trial's samples summarised and judged by its stage's checks (08 §5). Pure: synthetic samples, no clock."""

import math

import numpy as np
import pytest

from host.safety.ladder import Ladder
from host.safety.trialmeter import TRIAL_MAX_S, Meter, Trial, judge, verdict


def trial(stage="S1", mode="balance", secs=12.0, tier="bring-up", scale=0.25):
    return Trial(mode=mode, stage=stage, tier=tier, scale=scale, t0=0.0, secs=secs)


def run(tr, pose=(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), n=120, radius=100.0):
    """n samples across the trial, a constant pose."""
    m = Meter(tr, np.zeros(6), radius)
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
    m = Meter(trial(), np.zeros(6), 100.0)
    m.sample(0.5, (50.0, 0.0, 0.0, 0.0, 0.0, 0.0))  # before the second half (6 s of 12)
    m.sample(7.0, (0.4, 0.0, 0.0, 0.0, 0.0, 0.0))
    assert m.summary("done", 0.0)["dev_mm"] == pytest.approx(0.4)


def test_a_non_finite_pose_fails_everything():
    m = run(trial(), pose=(math.nan, 0, 0, 0, 0, 0))
    assert not verdict("S1", m.summary("done", 0.0))[0]


def test_overrun_and_too_short_fail_s1():
    assert not verdict("S1", run(trial(secs=12.0)).summary("done", 0.01))[0]
    assert not verdict("S1", run(trial(secs=8.0)).summary("done", 0.0))[0]


def test_s2_needs_the_ball_seen_and_the_estimate_inside_the_plate():
    tr = trial("S2", secs=12.0)
    m = Meter(tr, np.zeros(6), 100.0)
    for i in range(120):
        t = i * 0.1
        m.sample(t, (0, 0, 0, 0, 0, 0), seen=t >= 1.0, est=(10.0, 0.0) if t >= 1.0 else None)
    assert verdict("S2", m.summary("done", 0.0))[0]
    m2 = Meter(tr, np.zeros(6), 100.0)
    for i in range(120):
        t = i * 0.1
        m2.sample(t, (0, 0, 0, 0, 0, 0), seen=t >= 1.0, est=(85.0, 0.0) if t >= 1.0 else None)  # 15 mm from the edge
    ok, checks = verdict("S2", m2.summary("done", 0.0))
    assert not ok and "estimate inside the plate" in [c.name for c in checks if not c.ok]


def test_s2_counts_a_lost_reset_after_the_first_sight():
    m = Meter(trial("S2"), np.zeros(6), 100.0)
    m.sample(1.0, (0,) * 6, seen=True, est=(0.0, 0.0))
    m.sample(1.1, (0,) * 6, lost=True)
    assert m.summary("done", 0.0)["lost_resets"] == 1


def test_s3_passes_on_a_hand_off_with_the_ball_held_to_the_end():
    m = Meter(trial("S3", mode="catch", tier="calibrated", scale=1.0), np.zeros(6), 100.0)
    m.sample(1.0, (0,) * 6, handed=True, held=True)
    m.sample(2.0, (0,) * 6, held=True)
    assert verdict("S3", m.summary("done", 0.0))[0]
    m.sample(3.0, (0,) * 6, held=False)
    assert not verdict("S3", m.summary("done", 0.0))[0]


def test_s4_passes_on_a_hit_predicted_inside_300_mm():
    m = Meter(trial("S4", mode="return", tier="calibrated"), np.zeros(6), 100.0)
    m.sample(1.0, (0,) * 6, hit=True, predicted=250.0)
    assert verdict("S4", m.summary("done", 0.0))[0]
    m.sample(2.0, (0,) * 6, predicted=350.0)
    assert not verdict("S4", m.summary("done", 0.0))[0]


def test_s5_wants_3_in_bring_up_and_10_once_calibrated():
    def streak(n, tier):
        m = Meter(trial("S5", mode="rally", tier=tier), np.zeros(6), 100.0)
        m.sample(1.0, (0,) * 6, streak=n)
        return verdict("S5", m.summary("done", 0.0))[0]
    assert streak(3, "bring-up") and not streak(3, "calibrated") and streak(10, "calibrated")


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
