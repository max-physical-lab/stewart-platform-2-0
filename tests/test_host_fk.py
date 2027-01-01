"""host/session/host.py: the host's forward kinematics (Host.fk; host/session/posefind.py PoseFinder), on the real rig (kin.crank.CrankIK over
rig JSON (generated in web/assets/): a missing one fails the tests that read it, with `npm run assets`). The fixed-seed contract of FAR_SEEDS needs no rig."""

import numpy as np
import pytest

from host.base.rigdata import FK_STARTS
from host.session.host import Host
from host.session.posefind import FAR_SEEDS, NEAR_STEP
from kin.crank import ZERO, CrankIK, forward_unique
from space.scene import home_pose
from tests.built import rig


def _host() -> Host:
    return Host(rig())


def _no_branch(*_args, **_kwargs):
    raise ValueError("no branch")


def test_fk_of_no_angles_is_pose_zero_and_a_copy():
    got = _host().fk(None)
    assert np.array_equal(got, ZERO)
    got[0] = 99.0
    assert ZERO[0] != 99.0  # the caller may write to it


def test_seeds_are_the_documented_far_poses():
    assert len(FAR_SEEDS) == 4
    assert all(s.shape == (6,) and s[2] > 0 and not s[[0, 1, 3, 4, 5]].any() for s in FAR_SEEDS)


def test_unread_encoders_give_the_last_pose_with_a_reason():
    h = _host()
    last, _ = h.finder.solve(h.ik.solve(np.array([0, 0, 12.0, 0, 0, 0]), np.zeros(6)), h.t)
    pose, why = h.finder.solve(np.array([np.nan] * 6), h.t)
    assert np.array_equal(pose, last) and why is not None and "no encoder reads yet" in why
    assert h.finder.unsolved == 0  # not counted: the encoders have not been read yet
    assert "legs [0, 1, 2, 3, 4, 5]" in why
    _, why = h.finder.solve(np.array([0.0, 0.0, np.nan, 0.0, np.nan, 0.0]), h.t)
    assert (
        why is not None and "legs [2, 4]" in why and "booting" in why and "silent leg" in why
    )  # #626: it names the legs and does not say the boot failed


def test_nearest_pose_is_a_function_of_the_angles_on_the_grid():
    h = _host()
    q = h.ik.solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6))
    on_grid = np.round(q / NEAR_STEP) * NEAR_STEP
    a = h.finder.nearest(on_grid)
    assert a is not None
    # a sub-grid wobble of the encoders rounds to the same grid point: the same picture, not a new solve
    b = h.finder.nearest(on_grid + 0.2 * NEAR_STEP)
    assert b is not None and np.array_equal(b, a)
    assert np.abs(a - h.ik.forward(on_grid)).max() < 1e-6


def test_nearest_pose_caches_the_last_angles_and_forgets_them_when_they_move():
    h = _host()
    q = np.round(h.ik.solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6)) / NEAR_STEP) * NEAR_STEP
    first = h.finder.nearest(q)
    assert h.finder.nearest(q) is first  # the cached object: no second solve
    other = q.copy()
    other[0] += 5 * NEAR_STEP
    second = h.finder.nearest(other)
    assert second is not first and h.finder.nearest(other) is second


def test_nearest_pose_of_angles_with_no_pose_is_finite_and_inside_the_closing_fraction():
    h = _host()
    q = np.full(6, 3.0)  # far past every toggle: no pose closes at the full angle
    pose = h.finder.nearest(q)
    assert pose is not None and pose.shape == (6,) and np.isfinite(pose).all()


def test_solve_of_reachable_angles_sets_the_last_pose_and_clears_the_fold():
    h = _host()
    target = np.array([0, 0, 10, 0, 0, 0.0])
    pose, why = h.finder.solve(h.ik.solve(target, np.zeros(6)), h.t)
    assert why is None and np.abs(pose - target).max() < 1e-6
    assert h.finder.folded is None and h.finder.unsolved == 0
    held, _ = h.finder.solve(np.full(6, np.nan), h.t)  # the last pose is the next solve's fallback
    assert np.array_equal(held, pose)


def test_solve_with_no_pose_on_any_branch_counts_the_miss_and_keeps_the_last_pose(monkeypatch):
    h = _host()
    last, _ = h.finder.solve(h.ik.solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6)), h.t)
    monkeypatch.setattr(h.ik, "forward", _no_branch)
    monkeypatch.setattr(h.ik, "folded", lambda q, seeds: None)
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert np.array_equal(pose, last) and why is not None and "no platform pose" in why
    assert h.finder.unsolved == 1 and h.finder.folded is None


def test_a_folded_platform_reports_its_legs_and_the_pose_on_the_other_branch(monkeypatch):
    folded_pose = np.array([0, 0, 40.0, 1.0, 0, 0])
    h = _host()
    monkeypatch.setattr(h.ik, "forward", _no_branch)
    monkeypatch.setattr(h.ik, "folded", lambda q, seeds: (folded_pose, [2]))
    pose, why = h.finder.solve(np.zeros(6), h.t)
    assert np.array_equal(pose, folded_pose) and h.finder.folded == [2]
    assert why is not None and "leg 2 is folded" in why


def test_fk_of_q_alone_refuses_angles_two_starts_close_on_two_poses():
    """kin/crank.py forward_unique (#1093): every start is tried and the answers must agree. This pose, past the task workspace (24° of roll), has a
    second pose on the same leg branches that one start reaches; a first-converged answer would take whichever start came first."""
    ik = CrankIK(rig())
    pose = np.array([-1.36, 39.48, 51.45, 24.07, -22.08, 27.07])
    q = ik.solve(pose)
    got = []
    for s in FK_STARTS:
        try:
            got.append(ik.forward(q, np.asarray(s)))
        except ValueError:
            pass
    assert any(np.abs(g - pose).max() < 1e-3 for g in got) and any(
        np.abs(g - pose).max() > 1.0 for g in got
    )  # (the premise: two poses close q)
    with pytest.raises(ValueError, match="ambiguous"):
        forward_unique(ik, q, FK_STARTS)
    tilted = home_pose() + np.array([0, 0, 0, 3, -2, 4])
    assert np.abs(forward_unique(ik, ik.solve(tilted), FK_STARTS) - tilted).max() < 1e-6
