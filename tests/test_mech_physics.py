"""The rigid model's physics on its own (f116335d^:tests/sim.test.mjs's checks of the JS twin,
ported): they hold on any twin, so they outlive the recorded JS outputs
(tests/test_mech_dynamics.py skips when the twin changes)."""

import math

import numpy as np
import pytest

from hwc.motor.emu.servo import RPM, Servo, SERVO_JSON
from mech.dynamics import SI, Dynamics
from twin.massmodel import mech_model, mesh_props
from space.tracked_platform import Platform
from space.scene import load_scene
from tests.built import _built

RATE = np.array([60, 0, 80, 30, -20, 40.0])  # mm/s, deg/s: a platform velocity to start from


@pytest.fixture(scope="module")
def twin():
    _built("model.glb")
    s = load_scene(meshes="render")
    return s.rig, mech_model(s.meshes, s.catalog, s.rig)


def _dyn(twin, pose):
    rig, mech = twin
    P = Platform(rig)
    q = P.solve(pose).q[:, 0].copy()
    return Dynamics(P, mech), q


def test_the_servo_reproduces_the_fit_step_for_step():
    import json

    js = json.loads(SERVO_JSON.read_text())
    p, par = js["params"], js["parity"]
    _, v, slew, target = par["cmd"]
    acc = 0 if slew is None or not math.isfinite(slew) else math.floor(256 - 20000 / (slew / RPM) + 0.5)
    s, th, om = Servo(p, 0.0), 0.0, 0.0
    s.command(0, target, v / RPM, acc)
    for i in range(int(par["t_end"] / p["dt"] + 1e-9) + 1):
        a = s.step(i * p["dt"], th, om)
        om += a * p["dt"]
        th += om * p["dt"]
        if i % par["every"] == 0:
            assert abs(th - par["theta"][i // par["every"]]) < 1e-9, i


def test_mesh_mass_properties_match_a_box():
    x, y, z = np.meshgrid([-5, 5], [-10, 10], [-20, 20], indexing="ij")
    V = np.stack([x.ravel(), y.ravel(), z.ravel()], 1).astype(float) + [1, 2, 3]
    F = np.array(
        [
            [0, 1, 3],
            [0, 3, 2],
            [4, 6, 7],
            [4, 7, 5],
            [0, 4, 5],
            [0, 5, 1],
            [2, 3, 7],
            [2, 7, 6],
            [0, 2, 6],
            [0, 6, 4],
            [1, 5, 7],
            [1, 7, 3],
        ]
    )
    vol, c, inertia = mesh_props(V, F)
    assert abs(vol - 8000) < 1e-6 and np.allclose(c, [1, 2, 3], atol=1e-9)
    assert np.allclose(inertia, np.diag([20**2 + 40**2, 10**2 + 40**2, 10**2 + 20**2]) * vol / 12, rtol=1e-9)


def test_the_mass_matrix_is_spd_and_gravity_is_the_potential_gradient(twin):
    pose = [3, -2, 5, 4, -3, 6]
    dyn, q = _dyn(twin, pose)
    m = dyn.model(pose)
    M, g = m["M"], m["g"]
    assert np.abs(M - M.T).max() < 1e-9 * np.diag(M).min()
    np.linalg.cholesky(M)  # positive definite
    d = 1e-5  # g = ∂V/∂q: move crank i by δ (the others fixed, FK)
    for i in range(6):
        e = np.eye(6)[i] * d
        fd = (dyn.potential(dyn.fk(q + e, pose)) - dyn.potential(dyn.fk(q - e, pose))) / (2 * d)
        assert abs(fd - g[i]) < 1e-3 * np.abs(g).max(), (i, fd, g[i])


def test_fk_inverts_ik_and_a_stale_chord_agrees_with_newton(twin):
    pose = np.array([4, 2, 8, 3, 5, -7.0])
    dyn, q = _dyn(twin, pose)
    assert np.abs(dyn.fk(q, np.zeros(6)) - pose).max() < 1e-6
    far = np.array([12, -9, 18, 9, -7, 14.0])
    dyn, q = _dyn(twin, far)
    assert np.abs(dyn.fk(q, np.zeros(6)) - far).max() < 1e-6  # Newton on the analytic Jacobian


def test_coriolis_terms_conserve_kinetic_energy_in_free_motion(twin):
    # actuators cancel gravity exactly (τ = g): ½ q̇ᵀMq̇ is conserved only if h is right
    def run(with_h: bool) -> float:
        dyn, q = _dyn(twin, np.zeros(6))
        pose = np.zeros(6)
        qd = dyn.model(pose)["Jq"] @ (RATE * SI)

        def acc(qq, vv):
            nonlocal pose
            pose = dyn.fk(qq, pose)
            m = dyn.model(pose, vv)
            return np.linalg.solve(m["M"], -m["h"] if with_h else np.zeros(6)), m["M"]

        def energy(qq, vv):
            return 0.5 * vv @ acc(qq, vv)[1] @ vv

        T0, dt = energy(q, qd), 2e-3
        for _ in range(40):  # RK4
            k1q, k1v = qd, acc(q, qd)[0]
            k2q, k2v = qd + dt / 2 * k1v, acc(q + dt / 2 * k1q, qd + dt / 2 * k1v)[0]
            k3q, k3v = qd + dt / 2 * k2v, acc(q + dt / 2 * k2q, qd + dt / 2 * k2v)[0]
            k4q, k4v = qd + dt * k3v, acc(q + dt * k3q, qd + dt * k3v)[0]
            q = q + dt / 6 * (k1q + 2 * k2q + 2 * k3q + k4q)
            qd = qd + dt / 6 * (k1v + 2 * k2v + 2 * k3v + k4v)
        return abs(energy(q, qd) / T0 - 1)

    drift, without = run(True), run(False)
    assert drift < 1e-3, drift
    assert without > 10 * drift, (without, drift)  # the test sees h


def test_the_coriolis_vector_is_the_lagrangian_form(twin):
    # h = Ṁq̇ − ½·∂(q̇ᵀMq̇)/∂q, M differenced through FK: catches what the energy test cannot
    # (a sign error in the zero-power gyroscopic ω × Iω term shows as ~10 %)
    d = 3e-4
    for pose in ([0, 0, 0, 0, 0, 0], [5, -8, 6, 7, -5, 10]):
        dyn, q = _dyn(twin, pose)
        qd = dyn.model(pose)["Jq"] @ (RATE * SI)
        h = dyn.model(pose, qd)["h"]

        def M(dq, dyn=dyn, q=q, pose=pose):
            return dyn.model(dyn.fk(q + dq, pose))["M"]

        Mdq = (M(qd * d) - M(-qd * d)) / (2 * d) @ qd
        ref = np.array(
            [Mdq[i] - (qd @ M(np.eye(6)[i] * d) @ qd - qd @ M(-np.eye(6)[i] * d) @ qd) / (4 * d) for i in range(6)]
        )
        assert np.linalg.norm(ref - h) / np.linalg.norm(ref) < 1e-4, pose
