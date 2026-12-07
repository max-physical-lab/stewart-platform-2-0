"""space/ikwalk.py is the recursion Platform.solve had in Python, compiled:
the same joint vectors bit for bit, the same failures (legs, jumps), on
poses from zero, chained pose to pose and unreachable; and, with a step cap
and depth small enough that the depth runs out (no pose of this rig's
space jumps at the real ones), the same jump failures."""

import numpy as np
import pytest

import space.tracked_platform as tracked_platform
from space.legkin import MAX_DEPTH, MAX_JOINT_STEP, pose_T
from core.angle import wrap
from space.tracked_platform import Platform
from space.scene import load_scene


def _reference(P, pose, max_step, max_depth):
    """The Python walk Platform.solve ran before (space/tracked_platform.py at 4c619b8)."""

    def walk(pose, depth):
        _, r = P._attempt(pose, P.qs, P.branches)
        if not r["ok"].all():
            return r["ok"], np.zeros(6, bool)
        bad = r["flip"] | (np.abs(wrap(r["q"] - P.qs)).max(-1) > max_step)
        if bad.any():
            if depth >= max_depth:
                return ~bad, bad
            fail = walk((np.asarray(pose) + P._last) / 2, depth + 1)
            return fail if fail is not None else walk(pose, depth + 1)
        P.qs, P._last = r["q"], np.array(pose, float)
        return None

    pose = np.asarray(pose, float)
    kept = P.save()
    fail = walk(pose, 0)
    if fail is None:
        return True, pose_T(pose, P.center), np.ones(6, bool), np.zeros(6, bool)
    P.restore(kept)
    return False, pose_T(P._last, P.center), *fail


@pytest.mark.parametrize("max_step, max_depth", [(MAX_JOINT_STEP, MAX_DEPTH), (np.radians(10), 4)])
def test_the_compiled_walk_is_the_recursion(monkeypatch, max_step, max_depth):
    monkeypatch.setattr(tracked_platform, "MAX_JOINT_STEP", max_step)
    monkeypatch.setattr(tracked_platform, "MAX_DEPTH", max_depth)
    rig = load_scene().rig
    new, ref = Platform(rig), Platform(rig)
    rng = np.random.default_rng(7)
    poses = rng.uniform(-1, 1, (1500, 6)) * [30, 30, 40, 12, 12, 40]
    poses[::7] *= 4  # out of reach
    fails = jumps = 0
    for n, p in enumerate(poses):
        if n % 3 == 0:  # from zero; else chained from the last solved pose
            new.reset()
            ref.reset()
        r = new.solve(p)
        ok, Tp, legs, jump = _reference(ref, p, max_step, max_depth)
        assert r.ok == ok, n
        assert np.array_equal(r.q, ref.qs) and np.array_equal(new.last(), ref.last()), n
        assert np.array_equal(r.Tp[0], Tp[0]) and np.array_equal(r.Tp[1], Tp[1]), n
        assert np.array_equal(r.legs_ok, legs) and np.array_equal(r.jump, jump), n
        fails += not ok
        jumps += bool(jump.any())
    assert 100 < fails < 1000, fails  # solved and failed alike
    assert jumps > 50 if max_depth < MAX_DEPTH else jumps == 0, jumps
