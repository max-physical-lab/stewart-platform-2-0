"""space/space.py is what web/motion/space.js was on the design geometry: walks
and slices from zero end where the JS ones did (frozen: tests/jsfixture.py) (within the boundary resolution
TOL), stopped by the same constraint on the same parts. With the
operational error they part: the JS bounds the ball to first order at its
twelve extremes only, the Python over the whole ball (space/error.py
reach, space/nbtree.py), so the machine's walks are held to the oracle
instead (space/oracle.py: the ball sampled, the IK and the full check)."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.kinematic import stop_text
from space.limits import Limits
from space.oracle import Oracle
from space.scene import ASSETS, load_scene
from space.space import TOL, Space, run
from tests import jsfixture

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)
TARGETS = ["0,-60,0,0,0,0", "0,0,0,25,0,0", "0,0,60,0,0,0", "40,0,20,0,0,0", "0,0,30,0,0,-40", "0,0,0,0,0,170"]


@pytest.fixture(scope="module")
def setup():
    scene = load_scene()
    C = Collider(scene)
    L = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    return Space(scene.rig, C, L, err=ERR), Space(scene.rig, C, L)


def _same_stop(a, b):
    assert (a is None) == (b is None)
    if a:
        assert a["type"] == b["type"] and (a.get("a"), a.get("b")) == (b.get("a"), b.get("b"))


def test_walks_end_where_the_js_ones_do(setup):
    sp = setup[1]
    walks = jsfixture.load("space_walks", "meshes", "catalog", "rig", "joint_limits", targets=TARGETS)
    for target, want in zip(TARGETS, walks, strict=True):
        r = sp.segment(sp.platform(), [float(x) for x in target.split(",")])
        _same_stop(r["stop"], want["stop"])
        assert (np.abs(r["pose"] - want["pose"]) <= 2 * TOL).all(), (target, r["pose"], want["pose"])
        assert stop_text(r["stop"]) == want["text"], target


def test_the_machines_walks_end_where_the_ball_is_clean(setup):
    """Each walk with the error ends where the oracle finds its ball clean,
    no farther along its segment than the design geometry's walk, and within
    3 mm/deg of it (the error costs these 1.5–1.6)."""
    oracle = Oracle()
    for target in TARGETS:
        to = np.array([float(x) for x in target.split(",")])
        P = oracle.space.platform()
        r = oracle.space.segment(P, to)
        why, _, _ = oracle.at(P, 60)
        assert why is None, (target, r["pose"], why)
        free = setup[1].segment(setup[1].platform(), to)["pose"]
        assert np.linalg.norm(free) - 3 <= np.linalg.norm(r["pose"]) <= np.linalg.norm(free) + 1e-9, (target, r["pose"], free)


def test_slices_end_where_the_js_ones_do(setup):
    sp = setup[1]
    slices = jsfixture.load("space_slices", "meshes", "catalog", "rig", "joint_limits", slices=[[3, 1], [1, -1]])
    for (axis, sign), want in zip([(3, 1), (1, -1)], slices, strict=True):
        got = {y["pass"]: y for y in sp.slice(sp.platform(), axis, sign) if "value" in y}
        for name in ("kinematic", "scan", "certify"):
            _same_stop(got[name]["stop"], want[name]["stop"])
            assert abs(got[name]["value"] - want[name]["value"]) <= 2 * TOL[axis], (axis, sign, name)


def test_a_walk_dropped_early_leaves_the_platform_where_it_was(setup):
    sp = setup[0]
    P = sp.platform()
    sp.segment(P, [0, 0, 10, 0, 0, 0])
    before = P.save()
    g = sp.walk(P, [0, 0, 40, 0, 0, 0])
    next(g)
    g.close()
    assert np.array_equal(P.save()[1], before[1]) and np.array_equal(P.save()[0], before[0])
    r = run(sp.walk(P, [0, 0, 20, 0, 0, 0]))
    assert r["stop"] is None and np.allclose(P.last(), [0, 0, 20, 0, 0, 0])


def test_a_check_moves_only_to_feasible_poses(setup):
    sp = setup[0]
    P = sp.platform()
    assert sp.check(P, [0, 0, 10, 0, 0, 0])["stop"] is None
    stop = sp.check(P, [0, 0, 0, 25, 0, 0])["stop"]
    assert stop["type"] == "joint" and "limit" in stop_text(stop)
    assert np.allclose(P.last(), [0, 0, 10, 0, 0, 0])
    with pytest.raises(ValueError, match="6 finite"):
        sp.segment(P, [0, 0, np.nan, 0, 0, 0])
