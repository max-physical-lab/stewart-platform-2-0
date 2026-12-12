"""The FK/IK copies pinned to kin/crank.py's CrankIK: space/ik.py's numba IK is pinned to kin/crank.py CrankIK within 1e-12 rad.

Allowed exception: space/ik.py's numba kernels stay a second IK, because merging them moves space's SEARCH signature and needs a space
rerun. They are pinned to CrankIK to 1e-12 rad only, not bit for bit.
twin/home.py is not a pure copy: it places each leg at its own home lift, which one platform pose cannot express (the platform
home pose's cranks are ±0.031 rad, not 0), so it has no CrankIK pose to pin to.

CrankIK.reach runs kin/crankkernel.py's distance-equation core (_core), so this pin covers that core too. Its candidates, newton and
forward are pinned separately by tests/test_crankkernel.py."""

from __future__ import annotations

import numpy as np
import pytest

from core.rig import zero_placement_of
from kin.crank import CrankIK, pose_of
from space.tracked_platform import Platform

SEED, N = 0, 40


def _poses(rig: dict) -> list[np.ndarray]:
    ik = CrankIK(rig)
    rng = np.random.default_rng(SEED)
    out = []
    while len(out) < N:
        p = np.array([*rng.uniform(-8, 8, 3), *rng.uniform(-3, 3, 3)])
        if ik.reach(p)[1].all():
            out.append(p)
    return out


@pytest.fixture(scope="module")
def pair(rig_json):
    return CrankIK(rig_json), Platform(rig_json)


def test_tracked_platform_cranks_agree_with_crankik(pair, rig_json) -> None:
    """space.tracked_platform's walk gives the crank of every leg that CrankIK gives, to float noise."""
    ik, plat = pair
    for p in _poses(rig_json):
        rep = plat.solve(p)
        assert rep.ok, f"walk refused {p}"
        q_ref, _ = ik.reach(p)
        np.testing.assert_allclose(rep.q[:, 0], q_ref, rtol=0, atol=1e-12)


def test_crankik_home_pose_is_the_rig_home(pair, rig_json) -> None:
    """The rig's platform home transform, as a pose, is the pose both solvers start from (cranks ±0.031 rad)."""
    ik, plat = pair
    h = zero_placement_of(rig_json)
    p = pose_of(np.array(h["R"], float), np.array(h["t"], float))
    q_ref, ok = ik.reach(p)
    assert ok.all()
    np.testing.assert_allclose(plat.solve(p).q[:, 0], q_ref, rtol=0, atol=1e-12)
