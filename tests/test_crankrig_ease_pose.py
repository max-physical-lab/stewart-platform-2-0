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
    from tests.current_geometry import current_platform

    rig, xml = current_platform()  # the current geometry (or skip): never the local web/assets
    return Dynamics(rig, xml=xml)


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
    assert b_heavy in (planpeak.SMOOTH, "amax") and b_home in (planpeak.SMOOTH, "amax")
    # the 0.8 s constant is gone: a pose-aware ease is the peak's change over what the pose can brake
    assert e_heavy < 0.05 and e_home < 0.05


def test_at_250_deg_s_the_smooth_budget_bounds_the_ease_and_the_chatter_term_is_not_used(dyn):
    """The planner's chatter term at 250 deg/s (chatter·ω) uses ~98% of a_max: the model leaves no torque to decelerate. The real machine ran
    these roundtrips (W-C: realised/planned 1.01), so the model is what is recorded as unverified, not obeyed: amax is used and the bound says so."""
    th0, to, dur = _path(dyn, HEAVY, peak=250.0)
    prog = np.linspace(0.0, dur, 40)
    th = _roundtrip(th0, to, prog, dur)
    dth = (to - th0) * (2 * np.pi / dur) * np.sin(2 * np.pi * prog[:, None] / dur) / 2
    ease, bound = planpeak.ease_for_path(dyn, RATE, th, dth, np.radians(amax_crank()))
    assert bound == planpeak.SMOOTH  # the smooth torque budget bounds the ease; the chatter term is excluded (unverified)
    assert ease >= 250.0 / amax_crank() * 0.95  # never shorter than the amax ease (min of the two bounds)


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
    # the smooth budget (inertia + gravity): the chatter term is excluded from the ease until it is verified (doc 16 §7.2), so the
    # check excludes it too. With it on, the same pause reads ~1.8 at 250 deg/s: the open question, recorded there, not hidden here.
    r = planpeak.trajectory_report(dyn, RATE, t, poses, chatter=False)
    assert r["util"] <= 1.0 + 0.05, (r["util"], ease, bound)
    assert r["util"] > 0.5, "the ease is set by this decel: the report should see it close to the bound"  # not a vacuous check
