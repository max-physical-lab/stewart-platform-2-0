"""The machine's symmetry (space/symmetry.py) and what the extents search
builds on it: the random tree (space/explore.py) inside the crank envelope,
the climb round the L0 × L1 clamps' wall (tests/symmetry.test.mjs and
tests/space.test.mjs's, ported)."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.explore import explore
from space.extent import AxisObjective, climb
from space.limits import Limits
from space.platform import Platform
from space.scene import ASSETS, load_scene
from space.space import SCAN, Space, run
from space.symmetry import crank_at, symmetries


@pytest.fixture(scope="module")
def scene():
    return load_scene()


@pytest.fixture(scope="module")
def limits(scene):
    return Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)


def _poses(n, seed=5, scale=1.0):
    rng = np.random.default_rng(seed)
    return [np.array([40, 40, 20, 10, 10, 25]) * scale * rng.uniform(-1, 1, 6) + [0, 0, 10, 0, 0, 0] for _ in range(n)]


def test_six_symmetries_each_a_permutation_of_the_legs(scene):
    G = symmetries(scene.rig)
    assert ["".join(map(str, g.leg)) for g in G] == ["012345", "234501", "450123", "105432", "321054", "543210"]
    assert [g.crank for g in G] == [1, 1, 1, -1, -1, -1]


def test_an_image_has_the_cranks_permuted(scene):
    P, G, n = Platform(scene.rig), symmetries(scene.rig), 0
    for p in _poses(40):
        P.reset()
        a = P.solve(p)
        if not a.ok:
            continue
        for g in G:
            P.reset()
            b = P.solve(g.pose(p))
            assert b.ok, (g.name, p)
            assert max(abs(b.crank_deg[i] - crank_at(g, a.crank_deg, i)) for i in range(6)) < 1e-6, (g.name, p)
            n += 1
    assert n >= 100


def test_the_kinematic_space_is_invariant(scene, limits):
    S, G, feasible = Space(scene.rig, None, limits, err=ERR), symmetries(scene.rig), 0
    P = S.platform()
    for p in _poses(150, seed=7, scale=2.0):
        p[3:] *= 1.5
        P.reset()
        here = S.check(P, p)["stop"] is None
        feasible += here
        for g in G:
            P.reset()
            assert (S.check(P, g.pose(p))["stop"] is None) == here, (g.name, p)
    assert 20 < feasible < 140, f"{feasible} of 150 feasible: the poses should straddle the boundary"


@pytest.fixture(scope="module")
def machine(scene, limits):
    return Space(scene.rig, Collider(scene), limits, err=ERR)


def test_a_random_tree_stays_inside_the_crank_envelope(machine):
    """The envelope is a soft limit that must never be tighter than a feasible command: the
    searches' angles are lower bounds, so a tree from a seed the build did not use is the witness."""
    crank = json.loads((ASSETS / "motion_space.json").read_text())["crank"]
    nodes = explore(machine, 100, 20261018)["nodes"]
    assert len(nodes) > 30
    for k, x in enumerate(nodes):
        for leg, q in enumerate(x["crankDeg"]):
            assert crank[leg]["min"] < q < crank[leg]["max"], (k, leg, q, crank[leg])


def test_a_climb_gets_past_the_clamps_wall(machine):
    """−y from zero: pushed to y −43 the pose sits on a curved wall of legs 0 and 1's rod_yoke
    clamps (< 1.5 mm for y in −44…−98 at x = z = 0); the pocket beyond reaches −120.8."""
    res = run(climb(machine, machine.platform(), AxisObjective(1, -1), step=SCAN))
    assert res["value"] > 110, res["value"]
