"""rl/env.py: the full-pose Balance vector env's contract (on a fixed law: tests/rl_law.json, a rl.fit output)."""

import json
from pathlib import Path

import numpy as np
import pytest

from rl.dr import DRSpec
from rl.drivekern import RING
from rl.env import PoseEnv
from rl.region import DELTA_BOX
from rl.teacher import Fixed
from rl.obs import ACTOR, CRITIC
from rl.region import unit

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


@pytest.fixture(scope="module")
def env():
    return PoseEnv(num_envs=16, law=LAW, seed=3, teacher=Fixed(0.5))


def _roll(env, steps, seed=0):
    o, _ = env.reset(seed=seed)
    rng = np.random.default_rng(seed)
    outs = [o]
    for _ in range(steps):
        o, *_ = env.step(rng.uniform(-1, 1, (env.num_envs, 6)) * 0.3)
        outs.append(o)
    return np.array(outs)


def test_spaces_and_types(env):
    o, _ = env.reset(seed=1)
    assert o.shape == (16, ACTOR + CRITIC) and o.dtype == np.float32
    o, r, te, tr, info = env.step(np.zeros((16, 6)))
    assert r.shape == (16,) and r.dtype == np.float32 and te.dtype == bool and tr.dtype == bool
    assert np.isfinite(o).all() and np.isfinite(r).all()


def test_seeded_runs_repeat(env):
    a, b = _roll(env, 30, seed=7), _roll(env, 30, seed=7)
    assert np.array_equal(a, b)


def test_autoreset_same_step(env):
    env.reset(seed=2)
    te = np.zeros(16, bool)
    info = {}
    a = np.zeros((16, 6))
    a[:, 3] = 1.0  # full roll one way: every ball leaves
    for _ in range(400):
        _, r, te, tr, info = env.step(a)
        if te.any():
            break
    assert te.any() and "final_obs" in info and "episode" in info
    i = info["final_idx"]
    assert set(i.tolist()) == set(np.flatnonzero(te | tr).tolist())
    assert (r[te] == 0).all() and not info["episode"]["survived"][np.isin(i, np.flatnonzero(te))].any()
    assert (env.steps[i] == 0).all() and (env.tick0[i] == 0).all()


def test_filter_tracks_the_ball(env):
    env.reset(seed=4)
    for _ in range(60):  # 0.6 s level: the host's filter has seen ~70 frames
        o, *_ = env.step(np.zeros((16, 6)))
    alive = env.steps == 60
    err = np.hypot(*(o[alive, 0:2] * 100 - o[alive, ACTOR:ACTOR + 2] * 100).T)
    assert alive.sum() >= 4 and np.median(err) < 3.0  # mm: noise ≤ 1 px, latency 10–40 ms


def test_the_shield_clips_and_the_actor_sees_it(env):
    env.reset(seed=5)
    rng = np.random.default_rng(0)
    for _ in range(20):
        raw = rng.uniform(-3, 3, (16, 6))
        o, r, *_ = env.step(raw)
        sp = env.ring[np.arange(16), (env.tick0 - 1) % RING]
        np.testing.assert_allclose(sp, env.base + np.clip(raw, -1, 1) * env.box, atol=1e-12)  # the box, nothing else
        np.testing.assert_allclose(o[:, ACTOR - 18:ACTOR - 12], np.clip(raw, -1, 1), atol=1e-6)  # the executed action


def test_the_plate_follows_a_held_setpoint():
    e = PoseEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0))
    e.reset(seed=0)
    a = np.zeros((2, 6))
    a[:, 0], a[:, 3] = 0.5, -0.5  # x +6 mm, roll −4°
    for _ in range(40):
        o, *_ = e.step(a)
    np.testing.assert_allclose(o[:, ACTOR + 4:ACTOR + 10], np.tile(a, (2, 1))[:2], atol=0.02)  # within 2 % of the box


def test_the_encoders_read_the_plate_on_their_slots_and_delta_holds_it():
    from rl.encoder import LINK, READ_P, SERVE

    e = PoseEnv(num_envs=4, law=LAW, dr=DRSpec(on=False), seed=1, teacher=Fixed(0.0))
    e.reset(seed=1)
    a = np.zeros((4, 6))
    a[:, 1], a[:, 4] = -0.4, 0.3
    ages = []
    for _ in range(60):
        o, *_ = e.step(a)
        ages.append(o[:, ACTOR - 6:ACTOR] * 0.02)
    ages = np.array(ages[5:])  # the reads that arrived: never newer than the link, never older than two slots
    assert ages.min() >= LINK - 1e-6 and ages.max() <= 2 * READ_P + SERVE + LINK + e.tick / e.sub + 1e-6
    np.testing.assert_allclose(o[:, ACTOR - 12:ACTOR - 6], a, atol=0.02)  # held: the reads' pose is the setpoint's
    d = PoseEnv(num_envs=4, law=LAW, dr=DRSpec(on=False), seed=1, teacher=Fixed(0.0), action="delta")
    d.reset(seed=1)
    rng = np.random.default_rng(0)
    for _ in range(20):  # the setpoint: the reads' pose (as the host has it at the decision) + a·DELTA_BOX boxes
        a, read = rng.uniform(-1, 1, (4, 6)), unit(d.enc.pose(np.arange(4), d.ep.level))  # (an axis held at home: 0)
        d.step(a)
        sp = d.ring[np.arange(4), (d.tick0 - 1) % RING]
        np.testing.assert_allclose(sp, d.base + np.clip(read + a * DELTA_BOX, -1, 1) * d.box, atol=1e-12)
    z = PoseEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=1, teacher=Fixed(0.0), enc=False)
    o, _ = z.reset(seed=1)
    assert (o[:, ACTOR - 12:ACTOR] == 0).all()


def test_nominal_draws_are_fixed():
    e = PoseEnv(num_envs=4, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0))
    e.reset(seed=0)
    assert len(e.models) == 1 and (e.ep.level == 0).all() and np.ptp(e.ep.latency) == 0 and (e.ep.drive == 1).all()


def test_deployed_policy_sees_what_the_env_actor_saw(env):
    """rl/policy.py RLPose builds the env's actor observation from the host's estimate, frames and its actions."""
    from types import SimpleNamespace

    from rl.policy import Actor, RLPose

    o, *_ = env.reset(seed=6)
    a = np.full((16, 6), 0.1)
    for _ in range(30):
        o, *_ = env.step(a)
    pol = RLPose(Actor([(np.zeros((6, ACTOR)), np.zeros(6))], law=LAW["inputs"]), 800.0, LAW)
    t = env.tick0 * env.tick
    for e in np.flatnonzero(env.kf.ok)[:4]:
        x = env.kf.x[e]
        est = {"ok": True, "pos": x[:, 0], "vel": x[:, 1], "bias": x[:, 2], "sigma": float(np.sqrt(env.kf.P[e, 0, 0]))}
        frames = [SimpleNamespace(t=h[0], ready=h[1], xy=h[2:4]) for h in env.hist[e] if h[1] > 0]
        pol.attach(SimpleNamespace(frames=frames))
        pol.acts[:] = env.acts[e]
        pol.see((env.enc.pose([e], env.ep.level[[e]])[0], env.enc.age([e], t[[e]])[0]))
        np.testing.assert_allclose(pol.obs(float(t[e]), est)[0], o[e, :ACTOR], rtol=1e-5, atol=1e-5)


def test_first_order_hold_ramps_the_setpoint_and_the_benchmark_draws_per_level():
    from rl.frontier import Serve

    e = PoseEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=0, teacher=Fixed(0.0), hold="foh")
    e.reset(seed=0)
    a = np.zeros((2, 6))
    a[:, 0] = 1.0
    e.step(a)
    ring = e.ring[0, (e.tick0[0] - e.per + np.arange(e.per)) % RING, 0] - e.base[0]
    np.testing.assert_allclose(ring, e.box[0] * (np.arange(1, e.per + 1) / e.per))  # 1/8 … 8/8 of the jump
    lv = Fixed(0.5).sample(3, np.random.default_rng(0))[0]
    s1, s2 = Serve(lv, 5), Serve(lv, 5)
    s2.sample(2)  # another order of play: level 2's draws do not move
    assert s1.dr_rng(2).random() == s2.dr_rng(2).random()
