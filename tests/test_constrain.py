"""The MuJoCo model carries the motion space's limits (space/constrain.py, run
by `npm run space`): the swept joint ranges, the crank envelope as each
servo's ctrlrange and the signature of the motion space they come from;
and in the simulation the R1 stop holds where the platform's IK would pass it.
"""

import math
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest

LIMIT = mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT
SETTLE_S = 3.0


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


def settle(m, crank_deg) -> mujoco.MjData:
    """Servos at the crank angles, gravity off, until it rests."""
    d = mujoco.MjData(m)
    saved = m.opt.gravity.copy()
    m.opt.gravity[:] = 0
    try:
        d.ctrl[:] = np.radians(crank_deg)
        for _ in range(int(SETTLE_S / m.opt.timestep)):
            mujoco.mj_step(m, d)
    finally:
        m.opt.gravity[:] = saved
    return d


def limited(m, d) -> set[str]:
    return {m.joint(d.efc_id[c]).name for c in range(d.nefc) if d.efc_type[c] == LIMIT}


def test_the_model_is_constrained_by_the_current_motion_space(mjcf_path, motion_space_json):
    texts = {t.get("name"): t.get("data") for t in ET.parse(mjcf_path).iter("text")}
    assert texts.get("motion_space") == motion_space_json["signature"], (
        "stewart.xml is not constrained by motion_space.json: run `npm run space`"
    )


def test_joint_ranges_are_the_swept_table(model, joint_limits_json):
    ranged = 0
    for leg, rows in enumerate(joint_limits_json["table"]):
        for row in rows:  # every leg joint, the gimbal's included
            j = model.joint(f"{row['joint']}{leg}")
            if not (row["min"] or row["max"]):
                assert not model.jnt_limited[j.id], j.name
                continue
            lo = math.radians(row["min"]["q"]) if row["min"] else -math.pi
            hi = math.radians(row["max"]["q"]) if row["max"] else math.pi
            assert model.jnt_limited[j.id] and np.allclose(j.range, [lo, hi], atol=1e-12), j.name
            ranged += 1
    assert ranged == 12  # R1 of every leg (one side) and R2 (both sides)


def test_servo_ctrlrange_is_the_crank_envelope(model, motion_space_json):
    for leg, c in enumerate(motion_space_json["crank"]):
        a = model.actuator(f"crank{leg}")
        assert model.actuator_ctrllimited[a.id]
        assert np.allclose(a.ctrlrange, np.radians([c["min"], c["max"]]), atol=1e-12)
        assert c["min"] < 0 < c["max"]  # home inside


def test_feasible_poses_touch_no_limit(model, platform_ik):
    sols = platform_ik([[0, 0, -18, 0, 0, 0], [0, 0, 0, 15, 0, 0], [0, 0, 0, -9, 0, 0], [12, -8, 10, 6, -5, 15]])[
        "solved"
    ]
    for sol in sols:
        assert sol["ok"]
        d = settle(model, sol["crankDeg"])
        assert not limited(model, d), sol["pose"]


PAST_DEG = (
    1.0  # how far past its R1 stop the IK must take a leg for the test's pose (a hair past is the stop's own tolerance)
)


def _past(sol, table, by: float = 0.0) -> set[str]:
    """The R1 joints the IK solution takes more than `by` degrees past their stop (joint_limits JSON)."""
    return {
        f"R1{leg}"
        for leg, q in enumerate(sol["q"])
        if (row := table[leg][2])
        and (
            (row["max"] and math.degrees(q[2]) > row["max"]["q"] + by)
            or (row["min"] and math.degrees(q[2]) < row["min"]["q"] - by)
        )
    }


def test_r1_stop_holds_past_the_limit(model, platform_ik, joint_limits_json):
    """A roll that closes kinematically but takes legs 3 and 4 (the pair a roll loads most) past R1: driven there, the joints stop
    at their range. The roll is searched, not fixed: the smallest from 20° that is PAST_DEG past (31° on the 11-30 geometry; 20° on
    an older one), so a geometry change moves the pose, not the test's claim."""
    table = joint_limits_json["table"]
    sols = platform_ik([[0, 0, 0, roll, 0, 0] for roll in range(20, 46)])["solved"]
    sol = next((s for s in sols if s["ok"] and _past(s, table, PAST_DEG)), None)
    assert sol is not None, "no roll in [20°, 45°] closes and takes a leg past R1"
    past = _past(sol, table)
    assert past == {"R13", "R14"}, (sol["pose"], past)
    d = settle(model, sol["crankDeg"])
    assert limited(model, d) == past
    for name in past:
        j = model.joint(name)
        q = d.qpos[model.jnt_qposadr[j.id]]
        assert j.range[0] - math.radians(0.5) < q < j.range[1] + math.radians(0.5), (name, math.degrees(q))
