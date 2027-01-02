"""The plant's parts against the models they port: servo, crank IK, drive, masses.

The servo against the JS it was frozen from (deleted in f116335d; tests/jsfixture.py), the crank IK against space/tracked_platform.py's,
the drive and the masses against the rigid model's mass model (twin/massmodel.py,
itself pinned to that JS: tests/test_mech_dynamics.py).
"""

import mujoco
import numpy as np
import pytest

from kin.crank import CrankIK, pose_of, pose_rotation
from hw.params import drive
from hwc.motor.emu.servo import Servo, load
from twin.massmodel import mech_model
from space.scene import load_scene
from tests import jsfixture
from tests.built import _built
from tests.stories import POSES

# jumps (acc 0), a speed cap, trapezoids (acc > 0), on a shaft twice the rotor
SERVO_CMDS = [[0, 3.0, 3000, 0], [0.05, -1.0, 600, 0], [0.1, 2.0, 3000, 120], [0.2, 0.5, 300, 30]]
SERVO_T, SERVO_LOAD = 0.3, 2.0  # s, × J0


@pytest.fixture(scope="module")
def mech():
    _built("model.glb")
    s = load_scene(meshes="render")
    return mech_model(s.meshes, s.catalog, s.rig)


def test_servo_port_matches_js_step_by_step():
    cmds, load_ = SERVO_CMDS, SERVO_LOAD
    js = np.array(jsfixture.load("servo_trace", "servo", cmds=cmds, T=SERVO_T, load=load_))
    p, _ = load(jsfixture.SERVO_FROZEN)  # the servo the JS ran on, not the refit
    sv, theta, omega, nxt, py = Servo(p), 0.0, 0.0, 0, []
    for k in range(len(js)):
        t = k * p["dt"]
        while nxt < len(cmds) and cmds[nxt][0] <= t + 1e-12:
            sv.command(t, *cmds[nxt][1:])
            nxt += 1
        a = sv.step(t, theta, omega)
        py.append(a)
        omega += a / load_ * p["dt"]
        theta += omega * p["dt"]
    assert np.abs(js).max() > 1e3  # the trace exercised the drive
    assert np.abs(np.array(py) - js).max() <= 1e-9 * np.abs(js).max()


def test_crank_ik_matches_the_platforms(rig_json, platform_ik):
    ik = CrankIK(rig_json)
    for sol in platform_ik(POSES)["solved"]:
        assert sol["ok"]
        q = ik.solve(sol["pose"])
        assert np.abs(q - np.radians(sol["crankDeg"])).max() < 1e-9, sol["pose"]


def test_crank_ik_refuses_out_of_reach(rig_json):
    with pytest.raises(ValueError, match="out of reach"):
        CrankIK(rig_json).solve([0, 0, 200, 0, 0, 0])


def test_pose_of_inverts_pose_rotation():
    for pose in POSES:
        back = pose_of(pose_rotation(*pose[3:]), pose[:3])
        assert np.allclose(back, pose, atol=1e-10)


def test_drive_matches_the_rigid_model(rig_json, mech):
    _, fixed = load()
    d = drive(rig_json, fixed["j0"])
    assert d["inertia"] == pytest.approx(mech.drive_inertia, rel=1e-12)
    assert d["efficiency"] == pytest.approx(mech.efficiency, rel=1e-12)
    assert d["ratio"] == mech.ratio
    assert fixed["j0"] == pytest.approx(mech.rotor_inertia, rel=1e-12)  # twin/massmodel.py ASSUMED = servo JSON


def test_mjcf_masses_match_the_rigid_model(mjcf_path, rig_json, mech):
    # both weigh the same parts at twin/materials.json; twin/massmodel.py from meshes,
    # MuJoCo from exact B-rep volumes; every leg body is a body of the MJCF
    m = mujoco.MjModel.from_xml_path(str(mjcf_path))
    for i, leg in enumerate(mech.legs):
        for b, body in zip(rig_json["bodies"], leg, strict=True):
            assert m.body(f"{b}{i}").mass[0] == pytest.approx(body.m, rel=5e-3), (b, i)
    assert m.body("plate").mass[0] == pytest.approx(mech.platform.m, rel=5e-3)
