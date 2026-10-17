"""space/ (Python, coal) is the JS it replaces (web/kin, web/collide): the
same IK, the same colliding and near pairs, the same clearances. The JS
side runs in tests/js_ref.mjs; these tests go with it."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from space.collide import Collider
from space.limits import Limits
from space.platform import Placement, Platform
from space.scene import ASSETS, load_scene

ROOT = Path(__file__).resolve().parent.parent
WALK = ["0,0,0,0,0,0", "0,0,30,0,0,0", "10,-20,25,5,-4,12", "0,-60,0,0,0,0", "0,0,0,0,0,-38",
        "0,0,0,0,0,170", "300,0,0,0,0,0", "0,0,30,12,0,0", "-15,8,-10,-6,9,-20", "0,-60,0,0,0,0"]
POSES = ["cad", "0,0,0,0,0,0", "0,0,30,0,0,0", "0,-45,0,0,0,0", "0,-55,0,0,0,0", "0,0,0,0,0,18",
         "0,0,0,25,0,0", "0,-70,0,0,0,0", "45,0,0,0,0,0", "0,0,-25,0,0,0", "0,0,0,0,22,0", "0,0,60,0,0,0"]


def js(what, poses):
    out = subprocess.run(["node", "tests/js_ref.mjs", what, *poses], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    return json.loads(out)


@pytest.fixture(scope="module")
def scene():
    return load_scene()


def test_ik_walks_as_the_js_does(scene):
    P = Platform(scene.rig)
    for pose, want in zip(WALK, js("kin", WALK)):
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
    for pose, want in zip(poses, js("check", poses) if margin is None else js("checkl", [str(margin), *poses])):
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
    sp, deep = Space(), 0  # before the server: a failure here leaves no process behind
    srv = subprocess.Popen(["node", "design/space_server.mjs"], cwd=ROOT, stdin=subprocess.PIPE,
                           stdout=subprocess.PIPE, text=True)
    ask = lambda **q: (srv.stdin.write(json.dumps({"id": 1, **q}) + "\n"), srv.stdin.flush(),  # noqa: E731
                       json.loads(srv.stdout.readline()))[2]
    try:
        assert json.loads(srv.stdout.readline())["ready"]
        session = ask(op="open")["session"]
        for pose in REPORT:
            a, b = ask(op="report", session=session, pose=pose), sp.report(pose)
            assert ("reach" in a) == ("reach" in b), pose
            assert np.allclose(sp.pose(), ask(op="state", session=session)["pose"], atol=1e-9)  # moved, or stayed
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
        srv.stdin.close()
        srv.wait(10)
    assert deep > 0  # the low poses press parts into each other: their depths are there


def test_the_space_signature_is_the_js_one(scene):
    """One SEARCH while both exist (space/space.py, web/motion/space.js): the same inputs
    sign the same. The JS search writes design/out/js_space.json only (the parity
    reference), so web/assets' file is always the Python one."""
    from space.error import ERR
    from space.space import SEARCH, space_signature
    from space.collide import CLEAR
    want = js("signature", [])[0]
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    assert SEARCH == want["search"]
    assert space_signature(scene.rig, scene.catalog, file, CLEAR, dict(ERR)) == want["machine"]
    assert space_signature(scene.rig, scene.catalog, file, CLEAR, None) == want["design"]
