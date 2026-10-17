"""The plant's parts against the JS sim they port: servo, crank IK, drive, masses.

Each Python piece of balance/ is compared with the JS module it mirrors, run
by node on the same inputs (tests/servo_trace.mjs, tests/ik_poses.mjs,
tests/mech_model.mjs).
"""

import json
import subprocess

import mujoco
import numpy as np
import pytest

from balance.kin import CrankIK, pose_of, pose_rotation
from balance.params import drive
from balance.servo import SERVO_JSON, Servo, load
from tests.conftest import ROOT, _built

POSES = [[0, 0, 0, 0, 0, 0], [0, 0, 25, 0, 0, 0], [0, 0, -25, 0, 0, 0],
         [15, -10, 10, 8, -6, 12], [0, 0, 0, 10, 0, 0], [0, 0, 0, 0, 0, 20], [20, 0, 0, 0, 0, 0]]


def _node(script: str, *args: str) -> dict:
    out = subprocess.run(["node", str(ROOT / "tests" / script), *args], capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"tests/{script} failed:\n{out.stderr}")
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def mech() -> dict:
    _built("model.glb")
    return _node("mech_model.mjs")


def test_servo_port_matches_js_step_by_step():
    # jumps (acc 0), a speed cap, trapezoids (acc > 0), on a shaft twice the rotor
    cmds = [[0, 3.0, 3000, 0], [0.05, -1.0, 600, 0], [0.1, 2.0, 3000, 120], [0.2, 0.5, 300, 30]]
    T, load_ = 0.3, 2.0
    js = np.array(_node("servo_trace.mjs", str(SERVO_JSON), json.dumps(cmds), str(T), str(load_))["alpha"])
    p, _ = load()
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


def test_crank_ik_matches_web_kin(rig_json, web_ik):
    ik = CrankIK(rig_json)
    for sol in web_ik(POSES)["solved"]:
        assert sol["ok"]
        q = ik.solve(sol["pose"], np.zeros(len(rig_json["legs"])))
        assert np.abs(q - np.radians(sol["crankDeg"])).max() < 1e-9, sol["pose"]


def test_crank_ik_refuses_out_of_reach(rig_json):
    with pytest.raises(ValueError, match="out of reach"):
        CrankIK(rig_json).solve([0, 0, 200, 0, 0, 0], np.zeros(6))


def test_pose_of_inverts_pose_rotation():
    for pose in POSES:
        back = pose_of(pose_rotation(*pose[3:]), pose[:3])
        assert np.allclose(back, pose, atol=1e-10)


def test_drive_matches_js(rig_json, mech):
    _, fixed = load()
    d = drive(rig_json, fixed["j0"])
    assert d["inertia"] == pytest.approx(mech["driveInertia"], rel=1e-12)
    assert d["efficiency"] == pytest.approx(mech["efficiency"], rel=1e-12)
    assert d["ratio"] == mech["ratio"]
    assert fixed["j0"] == pytest.approx(mech["rotorInertia"], rel=1e-12)  # params.js ASSUMED = servo.json


def test_mjcf_masses_match_js(mjcf_path, mech):
    # both weigh the same parts at web/sim/materials.json; the JS from meshes,
    # MuJoCo from exact B-rep volumes; the MJCF lumps rod_yoke into rod, fork
    # and mount into the plate
    m = mujoco.MjModel.from_xml_path(str(mjcf_path))
    names = mech["bodies"]
    for i, leg in enumerate(mech["legs"]):
        js = dict(zip(names, (b["m"] for b in leg)))
        assert m.body(f"crank{i}").mass[0] == pytest.approx(js["crank"], rel=5e-3)
        assert m.body(f"crank_yoke{i}").mass[0] == pytest.approx(js["crank_yoke"], rel=5e-3)
        assert m.body(f"rod{i}").mass[0] == pytest.approx(js["rod"] + js["rod_yoke"], rel=5e-3)
    plate = mech["platform"]["m"] + sum(leg[names.index(b)]["m"] for leg in mech["legs"]
                                       for b in ("fork", "mount"))
    assert m.body("plate").mass[0] == pytest.approx(plate, rel=5e-3)
