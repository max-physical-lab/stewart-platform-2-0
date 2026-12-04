"""host/analysis/e5rec.py analyse: a leg still over the hold bounds the released drive's holding torque from below by its gravity torque there;
a leg that moved bounds nothing. The bound is the largest such |g| (at the crank; at the motor ·η/N)."""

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
    q1 = q0 + np.radians([0, 0.001, 0, 0, 2.0, 0.005])  # leg 4 slid 2°: the others still (under STILL_DEG)
    rows = [{"k": 0, "phase": "on", "t": 0.0, "q": q0.tolist(), "pose": pose, "power": "on"}, {"k": 0, "phase": "released", "t": 8.0, "q": q1.tolist(), "pose": pose, "power": "off"}]
    (tmp_path / "frames.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    doc = e5rec.analyse(tmp_path)
    held = [i for i in range(6) if i != 4]
    assert doc["poses"][0]["held"] == [i != 4 for i in range(6)] and not doc["all_held"]
    assert np.isclose(doc["hold_crank_nm_at_least"], np.abs(g[held]).max(), atol=1e-4)
    assert np.isclose(doc["hold_motor_nm_at_least"], doc["hold_crank_nm_at_least"] * doc["efficiency"] / doc["ratio"])
