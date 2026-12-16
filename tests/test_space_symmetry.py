"""The machine's symmetry (space/symmetry.py) and what the extents search
builds on it: the random tree (space/explore.py) inside the crank envelope,
the climb round the L0 × L1 clamps' wall (ce37fe91^:tests/{symmetry,space}'s,
ported)."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.explore import explore
from space.extent import AxisObjective, climb
from space.limits import Limits
from space.tracked_platform import Platform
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
    assert [g.crank for g in G] == [(1,) * 6] * 3 + [(-1,) * 6] * 3  # sign(Q·dir · dir) · det Q, from rig JSON


def test_a_symmetry_the_cad_does_not_have_is_left_out_and_said(scene):
    """A crank axis 2 mm off its image (a CAD not three-fold): the rotations and mirrors
    that would map it are left out, with why; the identity stays."""
    import copy

    rig, said = copy.deepcopy(scene.rig), []
    rig["legs"][2]["joints"][0]["point"][2] += 2.0
    G = symmetries(rig, log=said.append)
    assert [g.name for g in G] == ["0°"] and len(said) == 5
    assert said[0] == "symmetry 120° left out: leg 0's crank axis lands 2.00 mm off leg 2's"  # the leg it maps onto


def test_a_crank_axis_turned_off_its_image_is_said(scene):
    """Leg 2's crank axis turned 1° about its point: along no leg's under the symmetries that map it."""
    import copy

    rig, said = copy.deepcopy(scene.rig), []
    j = rig["legs"][2]["joints"][0]
    d, c, s = np.array(j["dir"], float), np.cos(np.radians(1)), np.sin(np.radians(1))
    j["dir"] = [c * d[0] - s * d[1], s * d[0] + c * d[1], d[2]]  # about z: the CAD's dirs lie in z = 0
    G = symmetries(rig, log=said.append)
    assert [g.name for g in G] == ["0°"] and len(said) == 5
    assert said[0] == "symmetry 120° left out: leg 0's crank axis turns 1.0° off any leg's"


def _images_match_the_ik(rig):
    P, G, n = Platform(rig), symmetries(rig), 0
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


def test_an_image_has_the_cranks_permuted(scene):
    _images_match_the_ik(scene.rig)


def test_a_crank_turned_the_other_way_has_its_own_sign(scene):
    """Leg 1's crank axis reversed (its q[0] counts the other way): the signs are per
    leg, sign(Q·dir_j · dir_i) · det Q, and the images still are the IK's."""
    import copy

    rig = copy.deepcopy(scene.rig)
    rig["legs"][1]["joints"][0]["dir"] = [-x for x in rig["legs"][1]["joints"][0]["dir"]]
    G = symmetries(rig)
    # flipped wherever leg 1 maps or is mapped onto another (120°: 1→3, 5→1), against the CAD's
    assert [g.crank for g in G] == [
        (1, 1, 1, 1, 1, 1),
        (1, -1, 1, 1, 1, -1),
        (1, -1, 1, -1, 1, 1),
        (1, 1, -1, -1, -1, -1),
        (-1, 1, 1, -1, -1, -1),
        (-1, 1, -1, -1, 1, -1),
    ]
    _images_match_the_ik(rig)


def test_the_kinematic_space_is_invariant(scene, limits):
    S, G, feasible = Space(scene.rig, None, limits, err=ERR), symmetries(scene.rig), 0
    P = S.platform()
    for p in _poses(150, seed=7, scale=2.0):
        p[3:] *= 1.5  # 19 of these are feasible since every leg's reach holds over the whole ball (was 20+)
        P.reset()
        here = S.check(P, p)["stop"] is None
        feasible += here
        for g in G:
            P.reset()
            assert (S.check(P, g.pose(p))["stop"] is None) == here, (g.name, p)
    assert 10 < feasible < 140, f"{feasible} of 150 feasible: the poses should straddle the boundary"


@pytest.fixture(scope="module")
def machine(scene, limits):
    return Space(scene.rig, Collider(scene), limits, err=ERR)


@pytest.mark.slow  # 15 s in the push gate (test:changed 746f2d1, load ~10); the whole suite runs it
def test_a_random_tree_stays_inside_the_crank_envelope(machine, motion_space_json):
    """The envelope is a soft limit that must never be tighter than a feasible command: the
    searches' angles are lower bounds, so a tree from a seed the build did not use is the witness."""
    crank = motion_space_json["crank"]
    nodes = explore(machine, 100, 20261018)["nodes"]
    assert len(nodes) > 30
    for k, x in enumerate(nodes):
        for leg, q in enumerate(x["crankDeg"]):
            assert crank[leg]["min"] < q < crank[leg]["max"], (k, leg, q, crank[leg])


@pytest.mark.slow  # 36 s in the push gate (test:changed 746f2d1, load ~10)
def test_a_climb_gets_past_the_clamps_wall(machine):
    """−y from zero: pushed to y −43 the pose sits on a curved wall of legs 0 and 1's rod_yoke
    clamps (< 1.5 mm for y in −44…−98 at x = z = 0); the pocket beyond reaches −120.8."""
    res = run(climb(machine, machine.platform(), AxisObjective(1, -1), step=SCAN))
    assert res["value"] > 110, res["value"]


def test_reseed_climbs_an_objective_again_from_an_image_that_beats_it(scene):
    """A result for +x seeds −x through the mirror (x → −x); nothing beats either after; the
    replaced result stays among the returned (its pose is certified)."""
    from space.reseed import EPS, reseed

    G, zero = symmetries(scene.rig), [0.0] * 6
    r = lambda o, x: {
        "objective": o,
        "pose": [x, 0, 20, 0, 0, 0],
        "crankDeg": [0.0] * 6,
        "path": [zero, [x, 0, 20, 0, 0, 0]],
    }
    plus, minus = r(("axis", 0, 1), 10.0), r(("axis", 0, -1), -10.0 + EPS + 1)
    calls = []

    def seeded(jobs):  # the climb ends where the seed does
        calls.append(jobs)
        return [{"pose": seed[-1], "crankDeg": [0.0] * 6, "path": seed, "ms": 0.0} for _, seed in jobs]

    out = reseed([plus, minus], [], G, seeded, lambda o: f"{'+-'[o[2] < 0]}x", log=lambda *_: None)
    assert len(calls) == 1 and [o for o, _ in calls[0]] == [("axis", 0, -1)]  # one round, one seed
    assert out[0] is plus and out[1]["pose"][0] == pytest.approx(-10) and out[1]["via"] == "+x via mirror 0°"
    assert minus in out[2:]


def test_reseed_does_not_walk_a_seed_again(scene):
    """A result whose walk was cut holds what another walk of that stretch would find: a seed starting with it is not run."""
    from space.reseed import EPS, reseed

    G, zero = symmetries(scene.rig), [0.0] * 6
    mirror = next(g for g in G if g.name == "mirror 0°")
    r = lambda o, x: {
        "objective": o,
        "pose": [x, 0, 20, 0, 0, 0],
        "crankDeg": [0.0] * 6,
        "path": [zero, [x, 0, 20, 0, 0, 0]],
    }
    plus, minus = r(("axis", 0, 1), 10.0), r(("axis", 0, -1), -10.0 + EPS + 1)
    minus["walk"] = [mirror.pose(p) for p in plus["path"]]
    calls, said = [], []
    out = reseed([plus, minus], [], G, lambda jobs: calls.append(jobs), lambda o: f"{'+-'[o[2] < 0]}x", log=said.append)
    assert not calls and out == [plus, minus] and "not run" in said[0]


@pytest.mark.slow  # 43 s in the push gate (test:changed 746f2d1, load ~10)
def test_a_seed_whose_walk_ends_clean_is_climbed_on(machine):
    """ce37fe91^:tests/reseed.test.mjs's first case: a seed is climbed on from where its walk ends, not
    returned as it is (the −y seed ends at −20; the climb goes past the clamps' wall)."""
    from space.pipeline import extreme

    seed = [[0.0] * 6, [0, -20, 0, 0, 0, 0]]
    r = extreme(machine, "axis", 1, -1, seed)
    assert r["pose"][1] < -100, r["pose"]
    assert r["path"][0] == seed[0]


def test_reseed_returns_what_it_replaced_and_every_seeded_result(scene):
    """ce37fe91^:tests/reseed.test.mjs's second case."""
    from space.reseed import reseed

    zero = [0.0] * 6
    at = lambda pose: {"pose": pose, "crankDeg": [0.0] * 6, "path": [zero, pose], "stop": None}
    minus_y, plus_x = (
        {"objective": ("axis", 1, -1), **at([0, -10, 0, 0, 0, 0])},
        {"objective": ("axis", 0, 1), **at([50, 0, 0, 0, 0, 0])},
    )
    calls = []

    def run(jobs):
        calls.extend(jobs)
        return [{**at([0, -60, 0, 0, 0, 0]), "value": -60, "ms": 0.0} for _ in jobs]

    out = reseed(
        [minus_y, plus_x], [], symmetries(scene.rig), run, lambda o: str(o), log=lambda *_: None, seeds=1, rounds=1
    )
    assert any(o == ("axis", 1, -1) for o, _ in calls)  # +x's images reach farther for −y than −10
    assert any(r is minus_y for r in out) and any(r is plus_x for r in out)
    assert any(r["pose"][1] == -60 for r in out) and len(out) >= 3
