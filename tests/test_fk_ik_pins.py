"""The FK/IK copies pinned to balance/kin.py's CrankIK (docs/unify-plan/19-one-implementation.md §8, row P1.14h).

The numba kernels (space/ik.py, via space.platform's walk) stay separate code (merging their crank equation moves space's SEARCH
signature and needs a space rerun). Each copy is
checked against CrankIK here: a tolerance pin (active: agreement to 1e-12 rad, the float noise of two evaluation orders) and a
strict xfail on bit-identity (0 of 60 random poses are bit-identical today). The row removes the copy, so the xfail flips.
twin/home.py is not a pure copy: it places each leg at its own home lift, which one platform pose cannot express (the platform
home pose's cranks are ±0.031 rad, not 0), so it has no CrankIK pose to pin to; P1.14h decides its form."""

from __future__ import annotations

import numpy as np
import pytest

from balance.kin import CrankIK, pose_of
from space.platform import Platform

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


def test_space_platform_cranks_agree_with_crankik(pair, rig_json) -> None:
    """space.platform's walk gives the crank of every leg that CrankIK gives, to float noise."""
    ik, plat = pair
    for p in _poses(rig_json):
        rep = plat.solve(p)
        assert rep.ok, f"walk refused {p}"
        q_ref, _ = ik.reach(p)
        np.testing.assert_allclose(rep.q[:, 0], q_ref, rtol=0, atol=1e-12)


@pytest.mark.xfail(strict=True, reason="P1.14h (X71): space/ik.py's kernels are a second IK; bit-identity needs the one owner")
def test_space_platform_cranks_are_bit_identical_to_crankik(pair, rig_json) -> None:
    ik, plat = pair
    for p in _poses(rig_json):
        q_ref, _ = ik.reach(p)
        assert np.array_equal(plat.solve(p).q[:, 0], q_ref)


def test_crankik_home_pose_is_the_rig_home(pair, rig_json) -> None:
    """The rig's platform home transform, as a pose, is the pose both solvers start from (cranks ±0.031 rad)."""
    ik, plat = pair
    h = rig_json["platform"]["home"]
    p = pose_of(np.array(h["R"], float), np.array(h["t"], float))
    q_ref, ok = ik.reach(p)
    assert ok.all()
    np.testing.assert_allclose(plat.solve(p).q[:, 0], q_ref, rtol=0, atol=1e-12)
