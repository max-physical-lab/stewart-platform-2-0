"""host/rules/dynamics.py (MuJoCo's tree reduced through the welds) against mech/dynamics.py (the rigid model's own
derivation: body Jacobians by finite differences through the IK). Both move every body, the gimbal's yoke and
fork on their own joints. The lumped MJCF (yoke on the rod, fork on the plate: no spin) was 12 % off in h at
yaw −30°, which is why the spin is in the MJCF."""

import numpy as np
import pytest

from host.rules.dynamics import Dynamics
from mech.dynamics import Dynamics as RigidDynamics
from space.tracked_platform import Platform
from space.scene import load_scene
from twin.massmodel import mech_model

# measured 2026-12-01 (felix, the CASES above): M 1.64e-3, g 2.52e-3, h 2.45e-3, Jq 7e-11; bounds rounded up
MAX_M, MAX_G, MAX_H = 1.7e-3, 2.6e-3, 2.5e-3

CASES = [
    [[0] * 6, None],
    [[15, -10, 12, 8, -5, 10.0], [1, -2, 0.5, 3, -1, 2]],
    [[0, 0, 20, 0, 0, 0], [2] * 6],
    [[10, 5, 0, -10, 12, -30], [-2, 1, 0, 2, 1, -1]],
]


@pytest.fixture(scope="module")
def pair(rig_json):
    s = load_scene(meshes="render")
    return Dynamics(rig_json), mech_model(s.meshes, s.catalog, s.rig), s.rig


def test_dynamics_match_the_rigid_model(pair):
    dyn, mech, rig = pair
    rel = lambda a, b: np.abs(a - np.array(b)).max() / np.abs(b).max()
    worst = {"M": 0.0, "g": 0.0, "h": 0.0, "Jq": 0.0}
    for pose, qd in CASES:
        P = Platform(rig)
        P.solve(pose)
        js = RigidDynamics(P, mech).model(pose, qd)  # each pose solved from home, as the JS did
        m = dyn.model(np.array(pose, float), None if qd is None else np.array(qd, float))
        worst["M"] = max(worst["M"], rel(m["M"], js["M"]))
        worst["g"] = max(worst["g"], rel(m["g"], js["g"]))
        worst["Jq"] = max(worst["Jq"], rel(m["Jq"], js["Jq"]))
        if qd is not None:
            worst["h"] = max(worst["h"], rel(m["h"], js["h"]))
    assert worst["M"] <= MAX_M and worst["g"] <= MAX_G and worst["h"] <= MAX_H and worst["Jq"] < 1e-4, worst
