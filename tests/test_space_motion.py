"""space/space.py is web/motion/space.js: walks and slices from zero end
where the JS ones do (within the boundary resolution TOL), stopped by the
same constraint on the same parts, for the machine (the operational error)
and for the design geometry (none)."""

import json
import subprocess
from pathlib import Path

import numpy as np
import pytest

from space.collide import Collider
from space.error import ERR
from space.kinematic import stop_text
from space.limits import Limits
from space.scene import ASSETS, load_scene
from space.space import TOL, Space, run

ROOT = Path(__file__).resolve().parent.parent
TARGETS = ["0,-60,0,0,0,0", "0,0,0,25,0,0", "0,0,60,0,0,0", "40,0,20,0,0,0", "0,0,30,0,0,-40", "0,0,0,0,0,170"]


def js(*args):
    return json.loads(subprocess.run(["node", "tests/js_ref.mjs", *args], cwd=ROOT, check=True,
                                     capture_output=True, text=True).stdout)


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


@pytest.mark.parametrize("err", [True, False])
def test_walks_end_where_the_js_ones_do(setup, err):
    sp = setup[0 if err else 1]
    for target, want in zip(TARGETS, js("seg", *([] if err else ["--no-err"]), *TARGETS)):
        r = sp.segment(sp.platform(), [float(x) for x in target.split(",")])
        _same_stop(r["stop"], want["stop"])
        assert (np.abs(r["pose"] - want["pose"]) <= 2 * TOL).all(), (target, r["pose"], want["pose"])
        assert stop_text(r["stop"]) == want["text"], target


def test_slices_end_where_the_js_ones_do(setup):
    sp = setup[0]
    for (axis, sign), want in zip([(3, 1), (1, -1)], js("slice", "3,1", "1,-1")):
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
