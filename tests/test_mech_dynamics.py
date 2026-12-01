"""mech/dynamics.py's reach edge and FK fallback (the model's physics: tests/test_mech_physics.py)."""

import numpy as np
import pytest

from mech.dynamics import Dynamics, ReachBoundary
from twin.massmodel import ASSUMED, mech_model
from space.tracked_platform import Platform
from space.scene import load_scene
from tests.built import _built

JS_J0 = 129e-7  # kg·m²: the rotor inertia these checks were written on (servo.json's is 128 now)


@pytest.fixture(scope="module")
def mech():
    s = load_scene(meshes="render")
    return mech_model(s.meshes, s.catalog, s.rig, ASSUMED.with_(j0=JS_J0))


def test_a_pose_at_the_reach_edge_is_a_reach_boundary(mech):
    _built("model.glb")
    dyn = Dynamics(Platform(load_scene(meshes="render").rig), mech)
    lo, hi = 0.0, 400.0  # the edge of reach straight up: the pose closes, a neighbor does not
    while hi - lo > 1e-4:
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if dyn.crank_q([0, 0, mid, 0, 0, 0]) is not None else (lo, mid)
    assert dyn.crank_q([0, 0, lo, 0, 0, 0]) is not None
    for pose in ([0, 0, lo, 0, 0, 0], [0, 0, 400, 0, 0, 0]):
        with pytest.raises(ReachBoundary):
            dyn.model(pose)


def test_fk_falls_back_to_newton_when_the_chord_fails(mech):
    dyn = Dynamics(Platform(load_scene(meshes="render").rig), mech)
    pose = np.array([15, -10, 12, 8, -5, 10.0])
    J = dyn.model(pose)["Jq"]
    assert np.abs(dyn.fk(dyn.crank_q(pose), pose + 0.3, 0.2 * J) - pose).max() < 1e-8
