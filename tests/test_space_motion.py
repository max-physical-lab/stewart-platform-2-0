"""space/space.py (what the deleted JS motion space was, ce37fe91) on the design geometry: with the operational error the
machine's walks are held to the oracle (space/oracle.py: the ball sampled, the IK and the full check), and a
walk dropped early, a check, leave the platform where the contract says."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.stops import stop_text
from space.limits import Limits
from space.oracle import Oracle
from space.scene import ASSETS, load_scene
from space.space import Space, run

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)
TARGETS = ["0,-60,0,0,0,0", "0,0,0,25,0,0", "0,0,60,0,0,0", "40,0,20,0,0,0", "0,0,30,0,0,-40", "0,0,0,0,0,170"]


@pytest.fixture(scope="module")
def setup():
    scene = load_scene()
    C = Collider(scene)
    L = Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    return Space(scene.rig, C, L, err=ERR), Space(scene.rig, C, L)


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
        assert np.linalg.norm(free) - 3 <= np.linalg.norm(r["pose"]) <= np.linalg.norm(free) + 1e-9, (
            target,
            r["pose"],
            free,
        )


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
    Q = sp.platform()
    sp.segment(Q, [0, 0, 10, 0, 0, 0])
    # target 170 is a pinned far target past the roll limit; the boundary it stops at is derived by the walk
    edge = sp.segment(Q, [0, 0, 10, 170, 0, 0], meshes=False)
    assert edge["stop"] is not None and edge["stop"]["type"] == "joint"
    beyond = (
        edge["pose"][3] + 1.0
    )  # derived margin: 1.0°, 200× the roll TOL (0.005°) of the walk's boundary, so it lies past it
    stop = sp.check(P, [0, 0, 10, beyond, 0, 0])["stop"]
    assert stop["type"] == "joint" and "limit" in stop_text(stop)
    assert np.allclose(P.last(), [0, 0, 10, 0, 0, 0])
    with pytest.raises(ValueError, match="6 finite"):
        sp.segment(P, [0, 0, np.nan, 0, 0, 0])
