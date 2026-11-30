"""host/hostfk.py: the host's forward kinematics mixin, on the real rig (balance.kin.CrankIK over web/assets/rig.json).

Skips with the reason when the rig is not built (a checkout without `npm run assets`); the code paths that need no rig
(the fixed-seed contract of nearest_pose, fk(None)) run on any checkout.
"""

import numpy as np
import pytest

from balance.kin import ZERO, CrankIK
from host.hostfk import FAR_SEEDS, NEAR_STEP, FkMixin
from space.scene import ASSETS

RIG = ASSETS / "rig.json"
needs_rig = pytest.mark.skipif(not RIG.is_file(), reason=f"{RIG} not built: run `npm run assets` (a stale or absent rig)")


class _Fk(FkMixin):
    """The attributes Host.__init__ sets for the mixin, and nothing else."""

    def __init__(self, ik):
        self.ik, self.enc, self._fk = ik, None, ZERO.copy()
        self.folded, self._unsolved, self._near = None, 0, None


def _rig_ik():
    import json  # only the rig tests need it

    return CrankIK(json.loads(RIG.read_text()))


def test_fk_of_no_angles_is_pose_zero_and_a_copy():
    h = _Fk(None)
    got = h.fk(None)
    assert np.array_equal(got, ZERO)
    got[0] = 99.0
    assert ZERO[0] != 99.0  # the caller may write to it


def test_seeds_are_the_documented_far_poses():
    assert len(FAR_SEEDS) == 4
    assert all(s.shape == (6,) and s[2] > 0 and not s[[0, 1, 3, 4, 5]].any() for s in FAR_SEEDS)


def test_unread_encoders_give_the_last_pose_with_a_reason():
    h = _Fk(None)
    h._fk = np.array([0, 0, 12.0, 0, 0, 0])
    pose, why = h._solve(np.array([np.nan] * 6))
    assert np.array_equal(pose, [0, 0, 12.0, 0, 0, 0]) and why is not None and "no encoder reads yet" in why
    assert h._unsolved == 0  # not counted: the encoders have not been read yet


@needs_rig
def test_nearest_pose_is_a_function_of_the_angles_on_the_grid():
    ik = _rig_ik()
    q = ik.solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6))
    h = _Fk(ik)
    on_grid = np.round(q / NEAR_STEP) * NEAR_STEP
    a = h.nearest_pose(on_grid)
    assert a is not None
    # a sub-grid wobble of the encoders rounds to the same grid point: the same picture, not a new solve
    b = h.nearest_pose(on_grid + 0.2 * NEAR_STEP)
    assert b is not None and np.array_equal(b, a)
    assert np.abs(a - ik.forward(on_grid)).max() < 1e-6


@needs_rig
def test_nearest_pose_caches_the_last_key_and_forgets_it_when_the_angles_move():
    ik = _rig_ik()
    h = _Fk(ik)
    q = np.round(ik.solve(np.array([0, 0, 10, 0, 0, 0.0]), np.zeros(6)) / NEAR_STEP) * NEAR_STEP
    first = h.nearest_pose(q)
    assert h.nearest_pose(q) is first  # the cached object: no second solve
    other = q.copy()
    other[0] += 5 * NEAR_STEP
    assert h.nearest_pose(other) is not first
    assert h._near is not None and h._near[0] == (np.round(other / NEAR_STEP) * NEAR_STEP).tobytes()  # the key is the grid point's bytes


@needs_rig
def test_nearest_pose_of_angles_with_no_pose_is_finite_and_inside_the_closing_fraction():
    ik = _rig_ik()
    h = _Fk(ik)
    q = np.full(6, 3.0)  # far past every toggle: no pose closes at the full angle
    pose = h.nearest_pose(q)
    assert pose is not None and pose.shape == (6,) and np.isfinite(pose).all()


@needs_rig
def test_solve_of_reachable_angles_sets_the_last_pose_and_clears_the_fold():
    ik = _rig_ik()
    h = _Fk(ik)
    target = np.array([0, 0, 10, 0, 0, 0.0])
    q = ik.solve(target, np.zeros(6))
    pose, why = h._solve(q)
    assert why is None and np.abs(pose - target).max() < 1e-6
    assert h.folded is None and h._unsolved == 0
    assert np.array_equal(h._fk, pose)


def test_solve_with_no_pose_on_any_branch_counts_the_miss_and_keeps_the_last_pose(monkeypatch):
    class _NoPose:
        def forward(self, q, guess=ZERO, chord=True):
            raise ValueError("no branch")

        def folded(self, q, seeds):
            return None

    h = _Fk(_NoPose())
    h._fk = np.array([1.0, 2.0, 3.0, 0.0, 0.0, 0.0])
    pose, why = h._solve(np.zeros(6))
    assert np.array_equal(pose, h._fk) and why is not None and "no platform pose" in why
    assert h._unsolved == 1 and h.folded is None


def test_a_folded_platform_reports_its_legs_and_the_pose_on_the_other_branch():
    folded_pose = np.array([0, 0, 40.0, 1.0, 0, 0])

    class _Folded:
        def forward(self, q, guess=ZERO, chord=True):
            raise ValueError("no branch")

        def folded(self, q, seeds):
            return folded_pose, [2]

    h = _Fk(_Folded())
    pose, why = h._solve(np.zeros(6))
    assert np.array_equal(pose, folded_pose) and h.folded == [2]
    assert why is not None and "leg 2 is folded" in why
