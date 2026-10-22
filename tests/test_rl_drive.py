"""rl/: the reduced drive (rl/cascade.py, rl/fit.py drive_law) against the plant's drive (host/dynamics.py, balance/plant.py)."""

import json

import numpy as np

from balance.plant import ASSETS
from host.dynamics import Dynamics
from rl.cascade import constants, run
from rl.fit import INNER, SAMPLE, drive_frame, drive_law

BASE = [0.0, 0.0, 30.0, 0.0, 0.0, 0.0]
MACH = {"servo": None, "j0": None}


def _law():
    rig = json.loads((ASSETS / "rig.json").read_text())
    dyn = Dynamics(rig)
    fr = drive_frame(rig, BASE)
    return dyn, fr, {"drive": drive_law(fr, MACH, dyn.drive["ratio"]), "jq": fr["jq"]}


def test_static_sag_is_the_plants():
    """Held at home, each crank sags by −g/K, K the plant's holding stiffness (Dynamics.stiffness: η·N²·J0·kv·kp;
    tests/test_host_release.py pins the plant's sag to it): the reduced drive carries the gear's efficiency."""
    dyn, fr, law = _law()
    c = constants(law)
    r = np.zeros((6000, 6))  # 3 s at the fit's sample
    out = run(r, SAMPLE * 1e-4, c["td"], INNER, c["kp"], c["kv"], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"],
              c["minv"], c["g"], c["n_gear"], c["j0"], np.zeros(6), np.empty_like(r))
    assert np.abs(out[-1] - out[-200]).max() < 1e-6 * np.abs(out[-1]).max()  # settled
    want = -np.asarray(fr["g_q"]) / dyn.stiffness()
    assert np.allclose(out[-1], want, rtol=1e-3, atol=0)


def test_no_load_torque_is_the_plants():
    """One crank, nothing on it but its armature (Dynamics.drive inertia), g 0: q̈ = η·N·J0·α / I, the plant's
    actuator (gear η·N on ctrl J0·α, balance/plant.py) on the same armature."""
    from rl.cascade import drive_step

    dyn, _, law = _law()
    c = constants(law)
    d = dyn.drive
    minv = np.eye(6) / d["inertia"]
    q, qd, qdd = np.zeros(6), np.zeros(6), np.zeros(6)
    r = np.full(6, 1e-5)  # a small step: α = kv·kp·N·r, inside the ceiling
    drive_step(q, qd, qdd, r, 1e-4, c["kp"], c["kv"], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], minv,
               np.zeros(6), c["n_gear"], c["j0"])
    alpha = c["kv"] * c["kp"] * c["n_gear"] * r[0]
    assert alpha < c["amax"]
    assert np.allclose(qdd, d["efficiency"] * d["ratio"] * dyn.j0 * alpha / d["inertia"], rtol=1e-9)


def test_gravity_is_the_moving_weight():
    """Σ_k g_k·∂q_k/∂z (N, crank N·m through crank rad per m) lies between the plate's weight and the whole moving
    mass's (4.3 N, 15.97 N): g is crank-side N·m, no factor off (12.0 N, 2026-10-22)."""
    _, fr, _ = _law()
    fz = float(np.asarray(fr["g_q"]) @ np.asarray(fr["jq"])[:, 2])
    assert 4.3 < abs(fz) < 15.97
