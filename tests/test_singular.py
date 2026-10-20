"""mech/singular.py: the rod-line statics against the finite-difference kinematics (design/coverage.py,
mech/dynamics.py), and the servo-spring modes against a direct eigen-solve."""

import json

import numpy as np
import pytest

from design.coverage import jacobian
from mech.dynamics import Dynamics
from mech.model import mech_model
from mech.singular import drive_loop, geometry, metrics, servo_modes, transmission
from space.platform import Platform
from space.scene import ASSETS, load_scene
from tests.conftest import _built

POSES = ([0, 0, 0, 0, 0, 0], [0, 0, 30, 0, 0, 0], [10, -20, 40, 8, -5, 15], [-20, 15, 20, -6, 9, -25])


@pytest.fixture(scope="module")
def built():
    _built("model.glb")
    scene = load_scene(meshes="render")  # the masses' meshes; no collision meshes (not this test's)
    P = Platform(scene.rig)
    return P, Dynamics(P, mech_model(scene.meshes, scene.catalog, scene.rig))


@pytest.mark.parametrize("pose", POSES)
def test_jacobian_is_the_finite_difference_one(built, pose):
    P, D = built
    P.reset()
    r = P.solve(pose)
    m = metrics(P, r, pose)
    P.reset()
    P.solve(pose)
    fd = D.model(np.asarray(pose, float))["Jq"]
    assert np.abs(m["Jq"] - fd).max() <= 1e-7 * np.abs(fd).max()
    P.reset()
    P.solve(pose)
    cov = jacobian(P, pose)
    assert m["sJq"] == pytest.approx(cov["sigmaMin"], rel=1e-7)
    assert m["kJq"] == pytest.approx(cov["kappa"], rel=1e-7)


def test_statics_balance_the_wrench(built):
    """Rod forces f = A⁻ᵀw sum along the rod lines to the wrench; the crank torques B·f are the
    virtual-work ones, Jq⁻ᵀw."""
    P, _ = built
    pose = [10, -20, 40, 8, -5, 15]
    P.reset()
    tr = transmission(geometry(P, P.solve(pose), pose))
    w = np.array([3.0, -2.0, 5.0, 0.4, -0.1, 0.25])
    f = np.linalg.solve(tr["A"].T, w)
    assert np.allclose(tr["A"].T @ f, w)
    assert np.allclose(tr["B"] * f, np.linalg.solve(tr["Jq"].T, w))


def test_servo_modes_solve_the_eigenproblem(built):
    P, D = built
    pose = np.array([0, 0, 30, 0, 0, 0], float)
    P.reset()
    P.solve(pose)
    M = D.model(pose)["M"]
    sv = json.loads((ASSETS / "servo.json").read_text())
    k, c = drive_loop(D.mech, sv["params"], sv["fixed"])
    md = servo_modes(M, k, c)
    w2 = np.sort(np.real(np.linalg.eigvals(np.linalg.solve(M, k * np.eye(6)))))
    assert np.allclose(np.array(md["fn"]) * 2 * np.pi, np.sqrt(w2), rtol=1e-9)
    assert np.allclose(md["zeta"], c * np.sqrt(w2) / (2 * k), rtol=1e-9)
