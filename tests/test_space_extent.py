"""space/extent.py and space/home.py: the climb's semantics on a toy space
(the best slide, not the first; the path; P at the optimum), home's tie
rule, and the machine's home base at z0 30 against the JS run's
motion_space.json (same signature)."""

import json

import numpy as np
import pytest

from space.collide import CLEAR, Collider
from space.error import ERR
from space.extent import UNIT, AxisObjective, CrankObjective, climb, follow
from space.home import TIE, best, tilt
from space.limits import Limits
from space.scene import ASSETS, load_scene
from space.kin import DEG
from space.parity import SLACK, gate
from space.platform import Platform
from space.space import Space, run, space_signature


class ToyP:
    def __init__(self):
        self.p = np.zeros(6)

    def save(self):
        return self.p.copy()

    def restore(self, s):
        self.p = s.copy()

    def last(self):
        return self.p.copy()


class ToySpace:
    """Feasible: |p| ≤ 20 per coordinate and x ≤ 10 + max(0.1·y, −0.5·y): sliding
    −y gains five times what +y does. A walk goes straight and stops at the
    boundary (to 1e-6 of the way)."""

    def ok(self, p):
        return np.all(np.abs(p) <= 20) and p[0] <= 10 + max(0.1 * p[1], -0.5 * p[1])

    def walk(self, P, to, **_):
        a, b = P.last(), np.asarray(to, float)
        if self.ok(b):
            P.p, u = b, 1.0
        else:
            lo, hi = 0.0, 1.0
            while hi - lo > 1e-6:
                mid = (lo + hi) / 2
                lo, hi = (mid, hi) if self.ok(a + mid * (b - a)) else (lo, mid)
            P.p, u = a + lo * (b - a), lo
        yield
        return {"pose": P.last(), "u": u, "stop": None if u == 1 else {"type": "toy"}}


def test_climb_takes_the_best_slide():
    sp, P = ToySpace(), ToyP()
    out = run(climb(sp, P, AxisObjective(0, 1)))
    # the first slide that gains (+y) would end at x = 12 (y = 20); the best (−y) reaches the corner x = 20
    assert out["value"] == pytest.approx(20, abs=1e-3) and out["pose"][1] == pytest.approx(-20, abs=1e-3)
    assert np.array_equal(P.last(), out["pose"])
    assert np.array_equal(out["path"][0], np.zeros(6))
    Q = ToyP()  # the path is walkable from its start and ends at the optimum
    f = run(follow(sp, Q, out["path"]))
    assert f["reached"] == len(out["path"]) - 1 and np.allclose(Q.last(), out["pose"], atol=1e-4)


def test_a_push_to_the_boundary_keeps_its_stop():
    sp, P = ToySpace(), ToyP()
    P.p = np.array([0, 0, 0, 0, 0, 0.0])
    out = run(climb(sp, P, AxisObjective(2, 1), h0=40 / UNIT[2]))  # z: one push to its bound
    assert out["value"] == pytest.approx(20, abs=1e-3) and out["stop"] == {"type": "toy"}


def test_best_breaks_ties_by_area():
    rows = [{"z0": 0, "cone": 10.0, "area": 900}, {"z0": 5, "cone": 10.0 - TIE / 2, "area": 1000},
            {"z0": 10, "cone": 10.0 - 2 * TIE, "area": 5000}, {"z0": 15, "stop": {"type": "reach"}}]
    assert best(rows)["z0"] == 5
    with pytest.raises(RuntimeError):
        best([{"z0": 0, "stop": {}}])


@pytest.fixture(scope="module")
def machine():
    scene = load_scene()
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    sp = Space(scene.rig, Collider(scene), Limits(file, scene.rig, scene.catalog), err=ERR)
    doc = json.loads((ASSETS / "motion_space.json").read_text())
    if doc["signature"] != space_signature(scene.rig, scene.catalog, file, CLEAR, ERR):
        pytest.skip("motion_space.json is not this geometry's (npm run space)")
    return sp, doc


def test_home_base_as_js(machine):
    sp, doc = machine
    js = next(b for b in doc["home"]["bases"] if b["z0"] == 30)
    P = sp.platform()
    out = run(tilt(sp, P, 30))
    # each direction's reach is a walk's stop: equal to TOL (0.005°) in t, so the cone; the area sums 24 of them
    assert out["cone"] == pytest.approx(js["cone"], abs=0.01)
    assert out["area"] == pytest.approx(js["area"], rel=2e-3)
    assert np.allclose(P.last(), [0, 0, 30, 0, 0, 0])  # back at the base


def _doc(sig="s", ext=10.0, crank=(-100.0, 100.0), z0=30, cone=18.0):
    e = {"min": -ext, "max": ext, "by": {"min": "-x", "max": "+x"}, "stop": {"min": "free", "max": "free"}}
    at = lambda k: {"min": list(-ext * np.eye(6)[k]), "max": list(ext * np.eye(6)[k])}  # noqa: E731
    return {"signature": sig, "crankMargin": 10, "extents": [{**e, "at": at(k)} for k in range(6)],
            "crank": [{"min": crank[0], "max": crank[1]}] * 6,
            "home": {"pose": [0, 0, z0, 0, 0, 0], "cone": cone, "area": 2200.0,
                     "bases": [{"z0": 30, "cone": cone, "area": 2200.0}]}}


def test_the_gate():
    tasks = {"signature": "s", "tasks": [{"task": "+x", "pose": [1.0] * 6, "path": [[0.0] * 6, [1.0] * 6]}]}
    walks = {"signature": "s", "walks": [{"task": "+x", "reached": 1, "of": 1, "pose": [1.0] * 6, "stop": None}]}
    assert gate(_doc(), _doc(), tasks, walks) == []
    assert gate(_doc(ext=10 + 2 * SLACK), _doc(), tasks, walks) == []  # farther: the better search
    assert any("extent" in f for f in gate(_doc(ext=10 - 2 * SLACK), _doc(), tasks, walks))
    no = lambda paths, skip: None  # noqa: E731 — the oracle finds the JS's claim clean
    bad = lambda paths, skip: "R0: leaves the IK"  # noqa: E731 — it finds the JS's claim failing
    assert any("extent" in f for f in gate(_doc(ext=10 - 2 * SLACK), _doc(), tasks, walks, refute=no))
    assert gate(_doc(ext=10 - 2 * SLACK), _doc(), tasks, walks, refute=bad) == []  # the JS's farther pose: wrong
    assert gate(_doc(ext=8, crank=(-70, 100)), _doc(), tasks, walks, refute=bad) == []  # its envelope with it
    assert any("home base" in f for f in gate(_doc(cone=17.0), _doc(), tasks, walks, refute=no))
    assert gate(_doc(cone=17.0), _doc(), tasks, walks, refute=bad) == []
    assert any("crank" in f for f in gate(_doc(crank=(-70, 100)), _doc(), tasks, walks))  # leaves out −90…−80
    assert any("signature" in f for f in gate(_doc(sig="t"), _doc(), tasks, walks))
    assert any("other tasks" in f for f in gate(_doc(), _doc(), tasks, {"signature": "s", "walks": []}))
    short = {"signature": "s", "walks": [{**walks["walks"][0], "reached": 0, "stop": "clearance …"}]}
    assert any("no oracle" in f for f in gate(_doc(), _doc(), tasks, short))
    assert gate(_doc(), _doc(), tasks, short, oracle=lambda t, w: None) == []
    assert any("bad" in f for f in gate(_doc(), _doc(), tasks, short, oracle=lambda t, w: "bad"))


def test_the_crank_objective_is_in_degrees():
    P = Platform(load_scene().rig)
    P.solve([0, 0, 20, 0, 0, 0])
    obj = CrankObjective(2, -1)
    assert obj.value(P) == pytest.approx(-P.last_q()[2][0] / DEG)
    g = obj.grad(P)  # deg per unit, P untouched
    assert np.allclose(P.last(), [0, 0, 20, 0, 0, 0]) and np.abs(g).max() > 0.1


def test_a_kinematic_climb_on_the_machine_restores_its_branch():
    scene = load_scene()
    sp = Space(scene.rig, None, Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog))
    P = sp.platform()
    out = run(climb(sp, P, AxisObjective(2, -1), meshes=False))  # −z: the R1 stops (−18.6 with the error)
    assert -21 < out["value"] * -1 < -15 and out["stop"]["type"] == "joint"
    Q = sp.platform()  # the path walks again to the same pose, the same cranks
    f = run(follow(sp, Q, out["path"], meshes=False))
    assert f["reached"] == len(out["path"]) - 1 and np.allclose(Q.last_q(), P.last_q(), atol=1e-6)
