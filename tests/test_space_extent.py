"""space/extent.py and space/home.py: the climb's semantics on a toy space
(the best slide, not the first; the path; P at the optimum), home's tie
rule, and the machine's home base at z0 30 against the one npm run space
recorded in motion_space JSON (same signature)."""

import json

import numpy as np
import pytest

from space.collide import CLEAR, Collider
from space.error import ERR
from space.extent import UNIT, AxisObjective, CrankObjective, climb, follow
from space.home import TIE, best, tilt
from space.limits import Limits
from space.scene import ASSETS, load_scene
from core.angle import DEG
from space.tracked_platform import Platform
from space.space import TOL, Space, run, space_signature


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
    rows = [
        {"z0": 0, "cone": 10.0, "area": 900},
        {"z0": 5, "cone": 10.0 - TIE / 2, "area": 1000},
        {"z0": 10, "cone": 10.0 - 2 * TIE, "area": 5000},
        {"z0": 15, "stop": {"type": "reach"}},
    ]
    assert best(rows)["z0"] == 5
    with pytest.raises(RuntimeError):
        best([{"z0": 0, "stop": {}}])


@pytest.fixture(scope="module")
def machine(motion_space_json):
    scene = load_scene()
    file = json.loads((ASSETS / "joint_limits.json").read_text())
    sp = Space(scene.rig, Collider(scene), Limits(file, scene.rig, scene.catalog), err=ERR)
    doc = motion_space_json
    if doc["signature"] != space_signature(scene.rig, scene.catalog, file, CLEAR, ERR):
        pytest.fail("motion_space.json is not this geometry's: run `npm run space` first")
    return sp, doc


def test_home_base_as_recorded(machine):
    sp, doc = machine
    rec = next(b for b in doc["home"]["bases"] if b["z0"] == 30)
    P = sp.platform()
    out = run(tilt(sp, P, 30))
    # each direction's reach is a walk's stop: equal to TOL (0.005°) in t, so the cone; the area sums 24 of them
    assert out["cone"] == pytest.approx(rec["cone"], abs=0.01)
    assert out["area"] == pytest.approx(rec["area"], rel=2e-3)
    assert np.allclose(P.last(), [0, 0, 30, 0, 0, 0])  # back at the base


def test_the_crank_objective_is_in_degrees():
    P = Platform(load_scene().rig)
    P.solve([0, 0, 20, 0, 0, 0])
    obj = CrankObjective(2, -1)
    assert obj.value(P) == pytest.approx(-P.last_q()[2][0] / DEG)
    g = obj.grad(P)  # deg per unit, P untouched
    assert np.allclose(P.last(), [0, 0, 20, 0, 0, 0]) and np.abs(g).max() > 0.1


def test_a_kinematic_climb_on_the_machine_restores_its_branch():
    scene = load_scene()
    sp = Space(
        scene.rig, None, Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    )
    P = sp.platform()
    out = run(climb(sp, P, AxisObjective(2, -1), meshes=False))  # −z: the R1 stops
    straight = sp.segment(
        sp.platform(), [0, 0, -100, 0, 0, 0], meshes=False
    )  # the same stop by a straight −z walk; target −100 is a pinned far target, only needs to lie past the stop
    assert out["stop"]["type"] == "joint" and straight["stop"]["type"] == "joint"
    # measured regression value: R1 stop −30.2 at the 108.6 mm build (the mesh-certified stops are not this meshes=False joint stop)
    assert -33 < -out["value"] < -27, out["value"]
    assert abs(out["value"] * -1 - straight["pose"][2]) <= 2 * TOL[2], (out["value"], straight["pose"][2])
    Q = sp.platform()  # the path walks again to the same pose, the same cranks
    f = run(follow(sp, Q, out["path"], meshes=False))
    assert f["reached"] == len(out["path"]) - 1 and np.allclose(Q.last_q(), P.last_q(), atol=1e-6)


def apart(sp, fresh):
    """A `do` as space/pipeline.py's: each call on a platform of its own, here last first, so no call can lean on an earlier one."""

    def do(fn, state, calls, **kw):
        out = []
        for args in reversed(calls):
            P = fresh()
            P.restore(state)
            out.append((run(fn(sp, P, *args, **kw)), P.save()))
        yield
        return out[::-1]

    return do


def test_a_climb_whose_slides_run_apart_is_the_same_climb():
    toy = ToySpace()
    scene = load_scene()
    machine = Space(
        scene.rig, None, Limits(json.loads((ASSETS / "joint_limits.json").read_text()), scene.rig, scene.catalog)
    )
    for sp, fresh, obj, kw in (
        (toy, ToyP, AxisObjective(0, 1), {}),
        (machine, machine.platform, CrankObjective(2, -1), {"meshes": False}),
    ):
        serial = run(climb(sp, fresh(), obj, **kw))
        split = run(climb(sp, fresh(), obj, do=apart(sp, fresh), **kw))
        assert split["value"] == serial["value"] and split["stop"] == serial["stop"]
        assert len(split["path"]) == len(serial["path"]) and np.array_equal(split["path"], serial["path"])
