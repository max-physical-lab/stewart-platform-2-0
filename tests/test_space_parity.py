"""space/ (Python, coal) is the JS it replaces (web/kin, web/collide): the
same IK, the same colliding and near pairs, the same clearances. The JS
side runs in tests/js_ref.mjs; these tests go with it."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from space.collide import Collider
from space.platform import Placement, Platform
from space.scene import load_scene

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


def test_the_collider_reports_what_the_js_does(scene):
    C, P, place = Collider(scene), Platform(scene.rig), Placement(scene.rig)
    for pose, want in zip(POSES, js("check", POSES)):
        P.reset()
        if pose == "cad":
            st = place.cad_state()
        else:
            r = P.solve([float(x) for x in pose.split(",")])
            assert r.ok == (want is not None), pose
            st = place.pose_state(r)
        rep = C.check(st)
        got = {(c["a"], c["b"], c["kind"]) for c in rep["collisions"]}
        assert got == {(c["a"], c["b"], c["kind"]) for c in want["collisions"]}, pose
        assert [(n["a"], n["b"]) for n in rep["near"]] == [(n["a"], n["b"]) for n in want["near"]], pose
        for a, b in zip(rep["near"], want["near"]):
            assert abs(a["d"] - b["d"]) < 1e-4, (pose, a["a"], a["b"])  # JS meshes are float32
