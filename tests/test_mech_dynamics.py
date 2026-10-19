"""mech/model.py and mech/dynamics.py against web/sim (params.js, massprops.js,
dynamics.js) on the same twin (frozen: tests/jsfixture.py); the model's
physics on its own: tests/test_mech_physics.py."""

import numpy as np
import pytest

from mech.dynamics import Dynamics, ReachBoundary
from mech.model import ASSUMED, mech_model
from space.platform import Platform
from space.scene import load_scene
from tests import jsfixture
from tests.conftest import _built

CASES = [[[0] * 6, None], [[15, -10, 12, 8, -5, 10], [1, -2, 0.5, 3, -1, 2]], [[0, 0, 20, 0, 0, 0], [2] * 6],
         [[10, 5, 0, -10, 12, -30], [-2, 1, 0, 2, 1, -1]]]
ASSUMED_CASE = {"J0": 200, "fill": 0.3}  # g·cm², 0–1
JS_J0 = 129e-7  # kg·m²: the recorded JS's rotor inertia (web/sim/params.js then; servo.json's is 128 now)


@pytest.fixture(scope="module")
def rec() -> dict:
    _built("model.glb")
    return jsfixture.load("mech_dyn", "meshes", "catalog", "rig", "materials", cases=CASES, assumed=ASSUMED_CASE)


def _rel(a, b) -> float:
    b = np.asarray(b, float)
    return float(np.abs(np.asarray(a, float) - b).max() / np.abs(b).max())


@pytest.fixture(scope="module")
def js(rec) -> dict:
    return rec["js"]


@pytest.fixture(scope="module")
def mech():
    s = load_scene(meshes="render")
    return mech_model(s.meshes, s.catalog, s.rig, ASSUMED.with_(j0=JS_J0))  # the inputs the JS was recorded on


def test_mass_model_matches_js(js, mech):
    # measured: m, c ≤ 1.3e-14, I ≤ 8.6e-12 relative (summation order; I about c cancels digits)
    j = js["mech"]
    for leg, jl in zip(mech.legs, j["legs"]):
        for b, jb in zip(leg, jl):
            assert _rel(b.m, jb["m"]) < 1e-12 and _rel(b.c, jb["c"]) < 1e-12
            assert _rel(b.I, np.reshape(jb["I"], (3, 3))) < 1e-10
    p = mech.platform
    assert _rel(p.m, j["platform"]["m"]) < 1e-12 and _rel(p.I, np.reshape(j["platform"]["I"], (3, 3))) < 1e-10
    assert _rel(p.c, j["platform"]["c"]) < 1e-12
    assert (mech.ratio, mech.rotor_inertia) == (j["ratio"], j["rotorInertia"])
    assert _rel(mech.efficiency, j["efficiency"]) < 1e-15 and _rel(mech.drive_inertia, j["driveInertia"]) < 1e-14
    for k, v in j["groups"].items():
        assert _rel(mech.groups[k], v) < 1e-14, k


def test_assumptions_carry_into_the_model(rec):
    j = rec["assumed"]
    s = load_scene(meshes="render")
    m = mech_model(s.meshes, s.catalog, s.rig, ASSUMED.with_(j0=ASSUMED_CASE["J0"] * 1e-7, fill=ASSUMED_CASE["fill"]))
    assert _rel(m.drive_inertia, j["driveInertia"]) < 1e-14 and _rel(m.legs[0][0].m, j["legs"][0][0]["m"]) < 1e-12


def test_dynamics_match_js(js, mech):
    # measured on the built twin: M, g, Jq, Jx ≤ 2.5e-11, h ≤ 2.6e-9 relative (IK roundoff
    # through the 1e-3 central differences; h's second difference is the noisiest)
    rig = load_scene(meshes="render").rig
    for (pose, qd), j in zip(CASES, js["cases"]):
        P = Platform(rig)
        P.solve(pose)
        dyn = Dynamics(P, mech)
        m = dyn.model(pose, qd)
        for k in ("M", "g", "Jq", "Jx", "Mx", "gx"):
            assert _rel(m[k], j[k]) < 1e-9, (pose, k, _rel(m[k], j[k]))
        if qd is not None:
            assert _rel(m["h"], j["h"]) < 1e-8, (pose, _rel(m["h"], j["h"]))
        assert _rel(dyn.potential(pose), j["potential"]) < 1e-12
        q = dyn.crank_q(pose)
        assert np.abs(q - j["q"]).max() < 1e-12
        guess = np.array(pose, float) + [0.3, 0.3, 0.3, 0.2, 0.2, 0.2]
        assert np.abs(dyn.fk(q, guess) - j["fk"]).max() < 1e-8
        assert np.abs(dyn.fk(q, guess, m["Jq"]) - j["fkChord"]).max() < 1e-8


def test_a_pose_at_the_reach_edge_is_a_reach_boundary(mech):
    _built("model.glb")
    dyn = Dynamics(Platform(load_scene(meshes="render").rig), mech)
    lo, hi = 0.0, 400.0  # the edge of reach straight up: the pose closes, a neighbor does not
    while hi - lo > 1e-4:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if dyn.crank_q([0, 0, mid, 0, 0, 0]) is not None else (lo, mid)
    assert dyn.crank_q([0, 0, lo, 0, 0, 0]) is not None
    for pose in ([0, 0, lo, 0, 0, 0], [0, 0, 400, 0, 0, 0]):
        with pytest.raises(ReachBoundary):
            dyn.model(pose)


def test_fk_falls_back_to_newton_when_the_chord_fails(mech):
    dyn = Dynamics(Platform(load_scene(meshes="render").rig), mech)
    pose = np.array([15, -10, 12, 8, -5, 10.0])
    J = dyn.model(pose)["Jq"]
    assert np.abs(dyn.fk(dyn.crank_q(pose), pose + 0.3, 0.2 * J) - pose).max() < 1e-8
