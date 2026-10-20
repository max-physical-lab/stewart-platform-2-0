"""The plate's give under a static load is the drives' (the servo springs through the legs, mech/singular.py),
not the MuJoCo loop closures': the bolts (twin/mjcf.py WELD_SOLIMP) were 31 % of it at pose 0
(docs/impulse-singularity.md §3)."""

import json

import numpy as np
import pytest

from balance.plant import Plant
from mech.model import mech_model
from mech.singular import drive_loop, geometry, transmission
from space.platform import Platform
from space.scene import ASSETS, load_scene
from tests.conftest import _built

LOADS = {"x": ([20.0, 0, 0, 0, 0, 0], 0), "z": ([0, 0, -20.0, 0, 0, 0], 2), "yaw": ([0, 0, 0, 0, 0, 1.0], 5)}


@pytest.fixture(scope="module")
def model():
    _built("stewart.xml")
    scene = load_scene(meshes="render")
    P = Platform(scene.rig)
    sv = json.loads((ASSETS / "servo.json").read_text())
    k, _ = drive_loop(mech_model(scene.meshes, scene.catalog, scene.rig), sv["params"], sv["fixed"])
    tr = transmission(geometry(P, P.solve(np.zeros(6)), np.zeros(6)))
    C = np.linalg.inv(k * tr["Jq"].T @ tr["Jq"])  # pose (m, rad) per wrench (N, N·m) about the center
    return P, C


@pytest.mark.parametrize("load", LOADS)
def test_the_plate_gives_as_the_drives(model, load):
    P, C = model
    p = Plant(ball=None, powered=True)
    p.advance(1.0)
    x0, q0 = p.pose().copy(), p.cranks()[0].copy()
    w, k = LOADS[load]
    p.flush()
    p.wrench[:] = w
    p.advance(p.t + 0.6)
    dx = p.pose() - x0
    want = (C @ np.array(w))[k] * (1e3 if k < 3 else 180 / np.pi)
    assert dx[k] / want == pytest.approx(1.0, abs=0.06)  # 1.04 at (0.99, 0.999); 1.44 at MuJoCo's default (0.9, 0.95)
    P.reset()
    q_need = P.solve(p.pose()).q[:, 0] - P.solve(x0).q[:, 0]
    chain = 1 - np.linalg.norm(p.cranks()[0] - q0) / np.linalg.norm(q_need)
    assert chain < 0.05  # the loop closures' share of the give (0.307 before)
