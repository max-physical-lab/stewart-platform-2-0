"""mech/dynamics.py's reach edge and FK (the model's physics: tests/test_mech_physics.py)."""

import inspect

import numpy as np
import pytest

from kin.crank import CrankIK
from mech.dynamics import SI, Dynamics, ReachBoundary
from twin.massmodel import ASSUMED, mech_model
from space.tracked_platform import Platform
from space.scene import load_scene
from tests.built import _built

JS_J0 = 129e-7  # kg·m²: the rotor inertia these checks were written on (servo JSON's is 128 now)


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


def test_fk_is_a_function_of_q_and_guess_only(mech):
    # the old chord took a caller's Jq, so the answer within tol depended on the call before it
    assert "J" not in inspect.signature(Dynamics.fk).parameters
    rig = load_scene(meshes="render").rig
    dyn = Dynamics(Platform(rig), mech)
    pose = np.array([15, -10, 12, 8, -5, 10.0])
    q = dyn.crank_q(pose)
    first = dyn.fk(q, pose + 0.3)
    assert np.abs(first - pose).max() < 1e-8  # accuracy as before
    dyn.fk(dyn.crank_q(pose * 0.5), np.zeros(6))  # an unrelated call in between
    again = dyn.fk(q, pose + 0.3)
    fresh = Dynamics(Platform(rig), mech).fk(q, pose + 0.3)
    assert np.array_equal(first, again) and np.array_equal(first, fresh)


def test_the_leg_model_is_the_kernel_leg_equation(mech):
    # the reuse premise: crank_q is the leg equation kin/crankkernel.py solves, and its analytic Jacobian is dq/dx
    rig = load_scene(meshes="render").rig
    P = Platform(rig)
    dyn, kin = Dynamics(P, mech), CrankIK(rig)
    for pose in ([15, -10, 12, 8, -5, 10.0], [-20, 5, -8, -6, 9, -12.0]):
        pose = np.asarray(pose, float)
        assert np.abs(dyn.crank_q(pose) - kin.solve(pose)).max() < 1e-12
        Jq = kin.jacobian(pose) / SI[None, :]
        assert np.abs(Jq - dyn.model(pose)["Jq"]).max() < 1e-7 * np.abs(Jq).max()  # the model's FD Jq
