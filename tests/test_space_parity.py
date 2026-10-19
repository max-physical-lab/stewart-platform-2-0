"""space/ (Python, coal) is the JS it replaced (web/kin, web/collide): the
same IK, the same colliding and near pairs, the same clearances as the JS
answered on these poses (frozen: tests/jsfixture.py)."""

import json

import numpy as np
import pytest

from space.collide import Collider
from space.limits import Limits
from space.platform import Placement, Platform
from space.scene import ASSETS, load_scene
from tests import jsfixture

pytestmark = pytest.mark.usefixtures("js_meshes")  # decided at the JS's mesh margin (no slack)

SCENE = ("meshes", "catalog", "rig")
WALK = ["0,0,0,0,0,0", "0,0,30,0,0,0", "10,-20,25,5,-4,12", "0,-60,0,0,0,0", "0,0,0,0,0,-38",
        "0,0,0,0,0,170", "300,0,0,0,0,0", "0,0,30,12,0,0", "-15,8,-10,-6,9,-20", "0,-60,0,0,0,0"]
POSES = ["cad", "0,0,0,0,0,0", "0,0,30,0,0,0", "0,-45,0,0,0,0", "0,-55,0,0,0,0", "0,0,0,0,0,18",
         "0,0,0,25,0,0", "0,-70,0,0,0,0", "45,0,0,0,0,0", "0,0,-25,0,0,0", "0,0,0,0,22,0", "0,0,60,0,0,0"]


@pytest.fixture(scope="module")
def scene():
    return load_scene()


def test_ik_walks_as_the_js_does(scene):
    P = Platform(scene.rig)
    for pose, want in zip(WALK, jsfixture.load("space_kin", "rig", walk=WALK), strict=True):
        r = P.solve([float(x) for x in pose.split(",")])
        assert r.ok == want["ok"] and r.legs_ok.tolist() == want["legs"], pose
        assert np.abs(r.q - np.array(want["q"])).max() < 1e-12, pose
        assert np.abs(r.plate[1] - want["plate"]["t"]).max() < 1e-9 and np.allclose(P.last(), want["last"]), pose


def test_solve_many_is_each_solved_from_the_same_state(scene):
    P = Platform(scene.rig)
    P.solve([0, 0, 20, 0, 0, 0])
    poses = np.random.default_rng(1).normal(0, 3, (12, 6))
    s0 = P.save()
    many = P.solve_many(poses)
    assert np.array_equal(P.save()[0], s0[0]) and np.array_equal(P.save()[1], s0[1])  # left as it was
    for pose, r in zip(poses, many):
        P.restore(s0)
        one = P.solve(pose)
        assert one.ok == r.ok and np.array_equal(one.q, r.q)


@pytest.mark.parametrize("margin", [None, 0.5])
def test_the_collider_reports_what_the_js_does(scene, margin):
    """Bare (the default margin, the meshes for every pair), and as balance/contacts.py asks
    (space/trajectory.py: the joint tables, at a margin the partner ranges were not swept at)."""
    C, P, place = Collider(scene), Platform(scene.rig), Placement(scene.rig)
    limits = None if margin is None else Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig,
                                                scene.catalog)
    poses = POSES if margin is None else POSES[1:]  # the tables judge joint angles: the CAD placement has none
    want_all = (jsfixture.load("space_check", *SCENE, poses=poses) if margin is None else
                jsfixture.load("space_check_limits", *SCENE, "joint_limits", poses=poses, margin=margin))
    for pose, want in zip(poses, want_all, strict=True):
        P.reset()
        if pose == "cad":
            st = place.cad_state()
        else:
            r = P.solve([float(x) for x in pose.split(",")])
            assert r.ok == (want is not None), pose
            st = place.pose_state(r)
        rep = C.check(st) if margin is None else C.check(st, margin=margin, limits=limits)
        got = {(c["a"], c["b"], c["kind"], c.get("joint")) for c in rep["collisions"]}
        assert got == {(c["a"], c["b"], c["kind"], c.get("joint")) for c in want["collisions"]}, pose
        assert [(n["a"], n["b"]) for n in rep["near"]] == [(n["a"], n["b"]) for n in want["near"]], pose
        for a, b in zip(rep["near"], want["near"]):
            assert abs(a["d"] - b["d"]) < 1e-4, (pose, a["a"], a["b"])  # JS meshes are float32


REPORT = [[0, 0, -20.31, 0, 0, 0], [0, 0, 30, 0, 0, 0], [0, -1, -46.5, 0, 0, 49.4], [0, -60, 0, 0, 0, 0],
          [0, 0, 400, 0, 0, 0], [5, 3, -30, 4, -3, 20]]  # cold, home, collapsed at yaw, a wall, no reach, low


def test_report_is_the_js_servers():
    """twin/space.py Space.report (host/safety.py's way out) against design/space_server.mjs's
    `report`, walked through the same poses (it moves the platform)."""
    from twin.space import Space
    walk = jsfixture.load("space_report", *SCENE, "joint_limits", poses=REPORT)
    sp, deep = Space(), 0
    try:
        for pose, w in zip(REPORT, walk, strict=True):
            a, b = w["report"], sp.report(pose)
            assert ("reach" in a) == ("reach" in b), pose
            assert np.allclose(sp.pose(), w["pose"], atol=1e-9)  # moved, or stayed
            if "reach" in a:
                assert a["reach"] == b["reach"]
                continue
            pa, pb = ({(p["a"], p["b"]): p["d"] for p in r["pairs"]} for r in (a, b))
            assert pa.keys() == pb.keys(), (pose, set(pa) ^ set(pb))
            # the JS says 0 for any contact; the Python how deep (−d, space/depth.py), at least 0
            assert all(pb[k] <= 0 if pa[k] == 0 else abs(pa[k] - pb[k]) < 1e-4 for k in pa), pose  # float32 meshes
            deep += sum(pb[k] < -1e-3 for k in pa if pa[k] == 0)
            ja, jb = ({(j["leg"], j["joint"]): j["past"] for j in r["joints"]} for r in (a, b))
            assert ja.keys() == jb.keys() and all(abs(ja[k] - jb[k]) < 1e-9 for k in ja), pose
    finally:
        sp.close()
    assert deep > 0  # the low poses press parts into each other: their depths are there
