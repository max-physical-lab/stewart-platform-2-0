"""rl/pivot.py: the pivot action frame is a coordinate change (geometry only) that keeps the box reachable."""

import json
from pathlib import Path

import numpy as np

from balance.kin import pose_rotation
from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.pivot import delta, rotation, to_pivot, to_pose
from rl.region import DELTA_BOX, box, unit
from rl.teacher import Fixed

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())
C = np.array([0.0, 0.0, 72.9])
BOX = box()


def test_rotation_is_the_plates_and_the_frames_invert():
    rng = np.random.default_rng(0)
    rpy = rng.uniform(-15, 15, (50, 3))
    assert np.allclose(rotation(rpy), [pose_rotation(*r) for r in rpy], atol=1e-12)
    piv = np.c_[rng.uniform(-8, 8, (50, 3)), rpy]
    assert np.allclose(to_pivot(to_pose(piv, C), C), piv, atol=1e-12)


def test_a_pure_tilt_leaves_the_pivot_in_place():
    """Rotation alone in the pivot frame: the plate point c stays where it is at rest (no slide under the ball)."""
    rpy = np.random.default_rng(1).uniform(-12, 12, (20, 3))
    pose = to_pose(np.c_[np.zeros((20, 3)), rpy], C)
    world_c = pose[:, :3] + np.einsum("kij,j->ki", rotation(pose[:, 3:]), C)
    assert np.allclose(world_c, C, atol=1e-9)


def test_every_pose_of_the_box_is_reachable_by_pivot_steps():
    """The delta family in the pivot frame, |a| ≤ 1 a step, shield-clipped: from home every sampled box pose (corners
    included) is reached exactly (the frame does not shrink what the actor can command)."""
    rng = np.random.default_rng(2)
    targets = np.r_[rng.choice([-1.0, 1.0], (32, 6)), rng.uniform(-1, 1, (32, 6))] * BOX
    cur = np.zeros_like(targets)
    step = DELTA_BOX * BOX
    for _ in range(60):
        a = np.clip((to_pivot(targets, C) - to_pivot(cur, C)) / np.where(step > 0, step, np.inf), -1, 1)
        cur = np.clip(unit(delta(cur, a, step, C)), -1, 1) * BOX
    assert np.abs(cur - targets).max() < 1e-6


def test_the_env_steps_in_the_pivot_frame():
    """PoseEnv(pivot_frame): a pure tilt step off the read pose keeps the pivot point's world position (as read)."""
    e = PoseEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0), action="delta", pivot_frame=True)
    e.reset(seed=0)
    read = e.enc.pose(np.arange(2), e.ep.level)
    a = np.array([[0, 0, 0, 0.6, -0.4, 0], [0, 0, 0, -0.3, 0.8, 0]], float)
    e.step(a)
    want = to_pose(to_pivot(read, e.pivot) + a * DELTA_BOX * e.box, e.pivot)
    np.testing.assert_allclose(e.held * e.box, np.clip(unit(want), -1, 1) * e.box, atol=1e-9)
    c_read = read[:, :3] + np.einsum("kij,j->ki", rotation(read[:, 3:]), e.pivot)
    c_new = want[:, :3] + np.einsum("kij,j->ki", rotation(want[:, 3:]), e.pivot)
    assert np.allclose(c_read, c_new, atol=1e-9)


def test_the_host_deploys_the_pivot_step_and_the_actor_carries_its_pivot(tmp_path):
    """RLPose: a pivot-frame delta actor sets off the reads as rl/env.py does; the pivot round-trips through its file."""
    from rl.policy import Actor, RLPose

    out = np.array([0.6, -1.0, 0.2, 1.0, -0.4, 0.0])
    act = Actor([(np.zeros((6, 70)), out)], law=LAW["inputs"], action="delta", pivot=C)
    act.save(tmp_path / "a.json")
    back = Actor.load(tmp_path / "a.json")
    assert back.pivot is not None and np.array_equal(back.pivot, C) and back.env_kw()["pivot_frame"]
    pol = RLPose(back, 800.0, LAW)
    pose = np.array([3.0, -2.0, 1.0, 0.5, -1.5, 0.0])
    pol.see((pose, np.full(6, 0.01)))
    sp = pol(0.0, {"ok": False})
    want = np.clip(unit(delta(pose, out, DELTA_BOX * BOX, C)), -1, 1)[0]
    np.testing.assert_allclose(sp, want * BOX, atol=1e-12)
