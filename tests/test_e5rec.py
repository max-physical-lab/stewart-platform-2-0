"""host/analysis/e5rec.py analyse: the release's step (the lash taken up, within TAKEUP_S) is not a failure to hold; a leg that does not creep
after it bounds the released drive's holding torque from below by its gravity torque there; a leg that creeps bounds nothing. The bound is the
largest such |g| (at the crank; at the motor ·η/N)."""

import json

import numpy as np

from core.rig import rig_of
from host.analysis import e5rec
from host.rules.dynamics import model_for
from space.scene import home_pose


def test_the_bound_is_the_largest_gravity_torque_a_still_leg_carried(tmp_path):
    pose = (np.asarray(home_pose(), float) + [0, 0, 0, 8, 0, 0]).tolist()
    dyn = model_for(rig_of())
    g = np.asarray(dyn.model(np.asarray(pose))["g"], float)
    q0 = np.zeros(6)
    stepped = q0 + np.radians([0.5, -1.0, 0, 0, 4.0, 0])  # the release's step (legs 0, 1, 4): taken up by TAKEUP_S
    q1 = stepped + np.radians([0, 0.001, 0, 0, 2.0, 0.005])  # then leg 4 creeps 2°: the others still (under STILL_DEG)
    rel = [(0.0, q0), (e5rec.TAKEUP_S / 2, stepped), (e5rec.TAKEUP_S, stepped), (8.0, q1)]
    rows = [{"k": 0, "phase": "on", "t": -0.1, "q": q0.tolist(), "pose": pose, "power": "on"}]
    rows += [{"k": 0, "phase": "released", "t": t, "q": q.tolist(), "pose": pose, "power": "off"} for t, q in rel]
    (tmp_path / "frames.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    doc = e5rec.analyse(tmp_path)
    held = [i for i in range(6) if i != 4]
    assert doc["poses"][0]["held"] == [i != 4 for i in range(6)] and not doc["all_held"]
    assert np.isclose(doc["hold_crank_nm_at_least"], np.abs(g[held]).max(), atol=1e-4)
    assert np.allclose(doc["poses"][0]["step_deg"], [0.5, -1.0, 0, 0, 4.0, 0], atol=1e-3) and np.isclose(
        doc["step_deg_max"], 4.0, atol=1e-3
    )
    assert np.isclose(doc["hold_motor_nm_at_least"], doc["hold_crank_nm_at_least"] * doc["efficiency"] / doc["ratio"])
