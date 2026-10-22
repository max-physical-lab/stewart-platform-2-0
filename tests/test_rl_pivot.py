"""rl/pivot.py: the pivot action frame is a coordinate change (geometry only) that keeps the box reachable."""

import json
from pathlib import Path

import numpy as np

from balance.kin import pose_rotation
from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.pivot import delta, of_law, rotation, to_pivot, to_pose
from rl.region import DELTA_BOX, box, unit
from rl.teacher import Fixed

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())
C = of_law(LAW)  # 72.87 mm
BOX = box()


def world(pose: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(k, 3) mm: where the plate point c (at rest) is at the pose."""
    return pose[:, :3] + np.einsum("kij,j->ki", rotation(pose[:, 3:]), c)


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
    assert np.allclose(world(pose, C), C, atol=1e-9)


def converge(c: np.ndarray) -> tuple[float, float]:
    """Steer pivot-frame steps (frame pivot c), shield-clipped, from home to sampled box poses (corners included): the
    worst final miss, and the worst drift of the true pivot C off the steps' own translation while the clip is inactive."""
    rng = np.random.default_rng(2)
    targets = np.r_[rng.choice([-1.0, 1.0], (32, 6)), rng.uniform(-1, 1, (32, 6))] * BOX
    cur, step, drift = np.zeros_like(targets), DELTA_BOX * BOX, 0.0
    for _ in range(60):
        a = np.clip((to_pivot(targets, c) - to_pivot(cur, c)) / np.where(step > 0, step, np.inf), -1, 1)
        want = unit(delta(cur, a, step, c, BOX))
        new = np.clip(want, -1, 1) * BOX
        free = (np.abs(want) <= 1).all(1)
        if free.any():
            drift = max(drift, float(np.abs(world(new, C) - world(cur, C) - a[:, :3] * step[:3])[free].max()))
        cur = new
    return float(np.abs(cur - targets).max()), drift


def test_every_pose_of_the_box_is_reachable_by_pivot_steps_and_the_pivot_is_the_balls():
    """The delta family in the pivot frame, |a| ≤ 1 a step: every sampled box pose is reached exactly (the frame does not
    shrink what the actor can command), and the true pivot moves only with the steps' translation (a tilt does not slide
    it). Reachability alone holds for any c; the drift does not: c = 0 or −C slide the pivot by ~C·Δθ."""
    miss, drift = converge(C)
    assert miss < 1e-6 and drift < 1e-9
    for wrong in (np.zeros(3), -C):
        assert converge(wrong)[1] > 1.0


def test_at_the_tilt_limit_the_pivot_does_not_slide():
    """Read pitch at the box, a_pitch = +1: the rotation stays clipped at the box and the shift is the clipped
    rotation's, so the pivot stays put (the shift of the unclipped rotation would slide it ~C·DELTA_BOX·box_pitch)."""
    read = np.array([[2.0, -1.0, 0.5, 3.0, BOX[4], 0.0]])
    a, step = np.array([[0, 0, 0, 0, 1.0, 0]]), DELTA_BOX * BOX
    new = np.clip(unit(delta(read, a, step, C, BOX)), -1, 1) * BOX
    assert new[0, 4] == BOX[4] and np.allclose(world(new, C), world(read, C), atol=1e-9)
    old = np.clip(unit(to_pose(to_pivot(read, C) + a * step, C)), -1, 1) * BOX  # the shift before the clip
    assert np.linalg.norm(world(old, C) - world(read, C)) > 2.0


def test_the_env_steps_in_the_pivot_frame():
    """PoseEnv(pivot_frame): a pure tilt step off the read pose keeps the pivot point's world position (as read)."""
    e = PoseEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0), action="delta", pivot_frame=True)
    e.reset(seed=0)
    read = e.enc.pose(np.arange(2), e.ep.level)
    a = np.array([[0, 0, 0, 0.6, -0.4, 0], [0, 0, 0, -0.3, 0.8, 0]], float)
    e.step(a)
    want = delta(read, a, DELTA_BOX * e.box, e.pivot, e.box)
    np.testing.assert_allclose(e.held * e.box, np.clip(unit(want), -1, 1) * e.box, atol=1e-9)
    assert np.allclose(world(read, e.pivot), world(want, e.pivot), atol=1e-9)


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
    want = np.clip(unit(delta(pose, out, DELTA_BOX * BOX, C, BOX)), -1, 1)[0]
    np.testing.assert_allclose(sp, want * BOX, atol=1e-12)


def test_env_and_host_step_alike_with_the_pivot_and_foh_through_the_clip():
    """End to end: one actor (a constant head), the same reads and previous setpoint through PoseEnv.step and RLPose
    (delta, pivot frame, FOH): every tick's setpoint agrees, including a step clipped in rotation and translation."""
    from rl.drivekern import RING
    from rl.policy import Actor, RLPose

    e = PoseEnv(num_envs=1, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0), action="delta", pivot_frame=True,
                hold="foh")
    e.reset(seed=0)
    act = Actor([(np.zeros((6, 70)), np.zeros(6))], law=LAW["inputs"], action="delta", pivot=e.pivot, hold="foh",
                hz=int(round(1 / (e.tick * e.per))))
    pol = RLPose(act, 1 / e.tick, LAW)
    assert pol.per == e.per
    steps = [(np.array([1.5, -0.8, 0.3, 2.0, -1.0, 0.0]), np.array([0.4, -0.6, 0.2, 0.7, -0.5, 0.0])),
             (np.array([0.9 * BOX[0], 0.0, 0.0, 0.0, BOX[4], 0.0]), np.array([1.0, 0.0, 0.0, 0.0, 1.0, 0.0]))]
    for read, out in steps:
        e.enc.pose = lambda idx, level, r=read: np.tile(r, (np.size(idx), 1))
        t0 = int(e.tick0[0])
        e.step(out[None])
        act.layers = [(np.zeros((6, 70)), out)]
        pol.see((read, np.full(6, 0.01)))
        host = np.array([pol(0.0, {"ok": False}) for _ in range(e.per)])
        np.testing.assert_allclose(e.ring[0, (t0 + np.arange(e.per)) % RING] - e.base, host, atol=1e-9)
    assert e.held[0, 0] == 1.0 and e.held[0, 4] == 1.0  # the second step was clipped in x and pitch


def test_the_host_refuses_a_wrong_pivot_or_family():
    """Actor.check: a pivot-frame actor is the delta family's, about this machine's pivot (rl/pivot.py of_law)."""
    import pytest

    from rl.policy import Actor

    c = of_law(LAW)
    assert Actor([(np.zeros((6, 70)), np.zeros(6))], law=LAW["inputs"], action="delta", pivot=c).check(LAW)
    for kw in ({"action": "pose", "pivot": c}, {"action": "delta", "pivot": c + [0, 0, 1.0]}, {"action": "delta", "pivot": c[:2]}):
        with pytest.raises(RuntimeError):
            Actor([(np.zeros((6, 70)), np.zeros(6))], law=LAW["inputs"], **kw).check(LAW)
