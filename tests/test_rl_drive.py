"""rl/: the reduced drive (rl/cascade.py, rl/fit.py drive_law) against the plant's drive (host/dynamics.py, balance/plant.py)."""

import json
from pathlib import Path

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


def test_overshoot_holds_each_envs_own_setpoint():
    """rl/overshoot.py: env i's ring rows carry env i's setpoint (not the last env's for all)."""
    from rl.drivekern import RING
    from rl.overshoot import hold_setpoint

    ring = np.zeros((3, RING, 6))
    sp = np.arange(18.0).reshape(3, 6)
    hold_setpoint(ring, np.full(3, 5, np.int64), 4, sp)
    for e in range(3):
        assert np.array_equal(ring[e, 5:9], np.tile(sp[e], (4, 1)))


def test_bank_stamps_the_code_that_labelled(monkeypatch, tmp_path):
    """rl/bank.py main: the code hash read once at the start names both the parts and the stamp (an edit to the label
    code during a long labelling does not stamp the old labels with the new code)."""
    import rl.bank as B

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    calls = iter(["c-start", "c-edited"])
    monkeypatch.setattr(B, "code", lambda: next(calls))
    monkeypatch.setattr(B.L, "load", lambda *a, **k: law)
    monkeypatch.setattr(B, "label", lambda lv, *a, **k: np.zeros((len(lv), 2)))
    B.main(["--n", "4", "-j", "1", "-o", str(tmp_path / "b.npz")])
    assert json.loads(str(np.load(tmp_path / "b.npz")["stamp"]))["code"] == "c-start"


def test_the_drive_fit_recovers_known_corrections_delay_included(monkeypatch):
    import copy

    import rl.fit as F
    from host.rate import RATE
    from rl.excite import stream

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    drv = {"drive": copy.deepcopy(law["drive"]), "jq": law["jq"]}
    base = np.asarray(law["base"], float)
    seq = stream(3, 1.5, base, RATE, box=np.array([12.0, 12, 8, 4, 2.5, 0]))
    y = F.to_cranks([{"u": seq, "x": seq}], np.array(law["jq"]), base)[0]
    true = [2e-3, 0.8, 1.5, 1.3, 1.0]  # the inertia scale is pinned (rl/fit.py BOUNDS: a gauge)
    drv["drive"]["corr"] = true
    y["x"] = np.zeros_like(y["u"])
    y["x"] = F.simulate(drv, y)
    monkeypatch.setitem(F.DE, "maxiter", 30)
    monkeypatch.setattr(F, "PRIOR", 0.0)  # the synthetic runs pin every scale: no flat direction to regularize
    rep = F.fit_drive(drv, [y])
    got = [rep["corr"][k] for k in F.CORR]
    assert abs(got[0] - true[0]) <= 1e-4 and np.allclose(got[1:], true[1:], rtol=0.05), got  # one local start missed


def test_fit_refuses_runs_recorded_elsewhere(tmp_path):
    """rl/fit.py --runs: a cache recorded under another stamp (plant, machine, code, settings, excitation) is refused."""
    from rl import fit

    runs = tmp_path / "runs.npz"
    np.savez(runs, runs=np.array([], dtype=object), rec=json.dumps({"inputs": "another", "excite": []}))
    import pytest

    with pytest.raises(RuntimeError, match="record afresh"):
        fit.main(["--seeds", "1", "--duration", "0.5", "--runs", str(runs), "-o", str(tmp_path / "law.json")])


def test_the_drive_fit_does_not_depend_on_the_worker_count(monkeypatch):
    """differential_evolution 'deferred' at any worker count: one and two workers give the same corrections."""
    import copy

    import rl.fit as F
    from host.rate import RATE
    from rl.excite import stream

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    drv = {"drive": copy.deepcopy(law["drive"]), "jq": law["jq"]}
    base = np.asarray(law["base"], float)
    seq = stream(3, 0.5, base, RATE, box=np.array([12.0, 12, 8, 4, 2.5, 0]))
    y = F.to_cranks([{"u": seq, "x": seq}], np.array(law["jq"]), base)[0]
    drv["drive"]["corr"] = [2e-3, 0.8, 1.5, 1.3, 1.0]
    y["x"] = F.simulate(drv, {**y, "x": np.zeros_like(y["u"])})
    monkeypatch.setitem(F.DE, "maxiter", 3)
    monkeypatch.setitem(F.DE, "popsize", 4)
    one = F.fit_drive(copy.deepcopy(drv), [y], workers=1)["corr"]
    two = F.fit_drive(copy.deepcopy(drv), [y], workers=2)["corr"]
    assert one == two


def test_the_speed_cap_is_the_f5_speed_the_machine_sends():
    """drive_law's vcap is the servo's cap on the machine: the F5 speed field wired() sends (RPM_MAX), not the field's
    range (SPEED_RPM)."""
    import inspect

    from balance.servo import RPM
    from host import machine

    _, _, law = _law()
    assert law["drive"]["vcap"] == machine.RPM_MAX * RPM < machine.SPEED_RPM * RPM
    assert '"speed": RPM_MAX' in inspect.getsource(machine.wired)
