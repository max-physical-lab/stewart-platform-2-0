"""The pause/resume ease is pose-aware (host/planpeak.py ease_for_path): at a heavily loaded pose the drive can decelerate less, so the
ease is longer, and the pause's own deceleration stays inside the planner's torque budget (trajectory_report's util ≤ 1)."""

from __future__ import annotations

import numpy as np
import pytest

from host import planpeak
from host.crankrig.crankmap import q_th, th_q
from host.crankrig.run import amax_crank

RATE = 800.0
HOME = np.array([0.0, 0.0, 32.5, 0.0, 0.0, 0.0])
HEAVY = np.array([0.0, 0.0, 40.0, 0.0, 20.0, 0.0])  # a tilted, high pose: the largest gravity torque of those tried (reachable here)


@pytest.fixture(scope="module")
def dyn():
    from host.dynamics import Dynamics
    from host.realtwin import rig_of

    return Dynamics(rig_of())


def _theta(dyn, pose):
    q = dyn.ik.solve(np.asarray(pose, float))  # radians, CrankIK's convention (pose 0 = θ 16)
    return np.array([q_th(i, np.degrees(q[i])) for i in range(6)])


def _roundtrip(th0, to, prog, dur):
    prog = np.asarray(prog, float)[:, None]
    return th0 + (to - th0) * (1 - np.cos(2 * np.pi * prog / dur)) / 2


def _path(dyn, pose, amp_deg=10.0, peak=60.0):
    th0 = _theta(dyn, pose)
    to = th0 + amp_deg
    dur = np.pi * amp_deg / peak
    return th0, to, dur


def _ease(dyn, pose):
    th0, to, dur = _path(dyn, pose)
    prog = np.linspace(0.0, dur, 40)
    th = _roundtrip(th0, to, prog, dur)
    dth = (to - th0) * (2 * np.pi / dur) * np.sin(2 * np.pi * prog[:, None] / dur) / 2
    return planpeak.ease_for_path(dyn, RATE, th, dth, np.radians(amax_crank()))


def test_a_heavy_pose_has_a_longer_ease_than_home_and_the_bound_is_named(dyn):
    e_home, b_home = _ease(dyn, HOME)
    e_heavy, b_heavy = _ease(dyn, HEAVY)
    assert e_heavy > e_home
    assert b_heavy in ("torque", "amax") and b_home in ("torque", "amax")
    # the 0.8 s constant is gone: a pose-aware ease is the peak's change over what the pose can brake
    assert e_heavy < 0.05 and e_home < 0.05


def test_at_250_deg_s_the_budget_has_no_room_to_brake_and_the_run_is_refused(dyn):
    """The planner's chatter term at 250 deg/s (chatter·ω) uses ~98% of a_max (W = 127.6 deg/s is the stream's ceiling for the same
    reason): no torque is left to decelerate, so the ease is undefined and ease_for_path refuses the pose. A finding, not a default."""
    th0, to, dur = _path(dyn, HEAVY, peak=250.0)
    prog = np.linspace(0.0, dur, 40)
    th = _roundtrip(th0, to, prog, dur)
    dth = (to - th0) * (2 * np.pi / dur) * np.sin(2 * np.pi * prog[:, None] / dur) / 2
    with pytest.raises(ValueError, match="no deceleration"):
        planpeak.ease_for_path(dyn, RATE, th, dth, np.radians(amax_crank()))


def test_the_pause_at_a_heavy_pose_stays_inside_the_torque_budget(dyn):
    """A pause from full speed at the heavy pose, its rate ramped to rest over the ease: the planner's own check (trajectory_report) reads
    its torque share ≤ 1 (the worst sample at the bound, up to the diagonal approximation's tolerance)."""
    th0, to, dur = _path(dyn, HEAVY)
    ease, bound = _ease(dyn, HEAVY)
    t = np.linspace(0.0, ease * 1.5, 800)  # the pause is ~2 ms: sampled finer than the host tick (the report's own grid decimates it)
    rate = np.clip(1.0 - t / ease, 0.0, 1.0)
    # a pause from full speed: the roundtrip's speed peaks at u = ¼ (prog = dur/4), so the ramp starts there
    prog = np.minimum(dur / 4 + np.concatenate([[0.0], np.cumsum((rate[1:] + rate[:-1]) / 2 * np.diff(t))]), dur)
    th = _roundtrip(th0, to, prog, dur)
    poses = []
    g = np.array(HEAVY, float)
    for k in range(len(th)):
        g = dyn.ik.forward(np.radians([th_q(i, th[k, i]) for i in range(6)]), guess=g, chord=False)
        poses.append(g.copy())
    r = planpeak.trajectory_report(dyn, RATE, t, poses)
    assert r["util"] <= 1.0 + 0.05, (r["util"], ease, bound)
    assert r["util"] > 0.5, "the ease is set by this decel: the report should see it close to the bound"  # not a vacuous check
