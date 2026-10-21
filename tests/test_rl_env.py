"""rl/env.py: the Balance vector env's contract (on a fixed law: tests/rl_law.json, a rl.fit output)."""

import json
from pathlib import Path

import numpy as np
import pytest

from rl.dr import DRSpec
from rl.env import OBS_ACTOR, OBS_CRITIC, BalanceEnv
from rl.kernels import RING
from rl.tilt import pose

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


@pytest.fixture(scope="module")
def env():
    return BalanceEnv(num_envs=16, law=LAW, seed=3)


def _roll(env, steps, seed=0, act=None):
    o, _ = env.reset(seed=seed)
    rng = np.random.default_rng(seed)
    outs = [o]
    for _ in range(steps):
        a = rng.uniform(-1, 1, (env.num_envs, 2)) if act is None else act
        o, r, te, tr, info = env.step(a)
        outs.append(o)
    return np.array(outs)


def test_spaces_and_types(env):
    o, _ = env.reset(seed=1)
    assert o.shape == (16, OBS_ACTOR + OBS_CRITIC) and o.dtype == np.float32
    assert env.observation_space.contains(o)
    o, r, te, tr, info = env.step(np.zeros((16, 2)))
    assert r.shape == (16,) and r.dtype == np.float32 and te.dtype == bool and tr.dtype == bool
    assert np.isfinite(o).all() and np.isfinite(r).all()


def test_seeded_runs_repeat(env):
    a, b = _roll(env, 30, seed=7), _roll(env, 30, seed=7)
    assert np.array_equal(a, b)


def test_autoreset_same_step(env):
    env.reset(seed=2)
    te = tr = np.zeros(16, bool)
    r, info = np.zeros(16), {}
    for _ in range(400):
        o, r, te, tr, info = env.step(np.ones((16, 2)))  # full tilt one way: every ball leaves
        if te.any():
            break
    assert te.any() and "final_obs" in info
    i = info["final_idx"]
    assert set(i.tolist()) == set(np.flatnonzero(te | tr).tolist())
    assert (r[te] == -20).all()
    assert (env.steps[i] == 0).all() and (env.tick0[i] == 0).all()


def test_filter_tracks_the_ball(env):
    env.reset(seed=4)
    for _ in range(60):  # 0.6 s level: the host's filter has seen ~70 frames
        o, *_ = env.step(np.zeros((16, 2)))
    alive = env.steps == 60
    err = np.hypot(*(o[alive, 0:2] * 100 - o[alive, OBS_ACTOR:OBS_ACTOR + 2] * 100).T)
    assert alive.sum() >= 4 and np.median(err) < 3.0  # mm: noise ≤ 1 px, latency 10–40 ms


def test_setpoints_stay_in_the_certified_family(env):
    env.reset(seed=5)
    rng = np.random.default_rng(0)
    for _ in range(80):
        env.step(rng.uniform(-1, 1, (16, 2)) * 3)  # out of range: clipped
        assert (np.hypot(*env.n.T) <= env.cap_sin + 1e-12).all()
        sp = env.ring[np.arange(16), (env.tick0 - 1) % RING]
        for e in range(16):
            np.testing.assert_allclose(sp[e], pose(env.n[e], env.c, env.base), atol=1e-12)
        assert np.all(sp[:, 5] == env.base[5])  # yaw untouched


def test_nominal_draws_are_fixed():
    e = BalanceEnv(num_envs=4, law=LAW, dr=DRSpec(on=False), seed=0)
    e.reset(seed=0)
    assert len(e.models) == 1 and (e.ep.level == 0).all() and np.ptp(e.ep.latency) == 0


def test_deployed_policy_sees_what_the_env_actor_saw(env):
    """rl/policy.py RLBalancer builds the env's actor observation from the host's estimate dict."""
    from rl.policy import Actor, RLBalancer

    o, *_ = env.reset(seed=6)
    for _ in range(30):
        o, *_ = env.step(np.full((16, 2), 0.1))
    rb = RLBalancer(Actor([(np.zeros((2, 14)), np.zeros(2))]), env.c, env.law["cap"])
    for e in np.flatnonzero(env.kf.ok)[:4]:
        x = env.kf.x[e]
        est = {"ok": True, "pos": x[:, 0], "vel": x[:, 1], "bias": x[:, 2], "sigma": float(np.sqrt(env.kf.P[e, 0, 0]))}
        rb.n, rb.w, rb.a = env.n[e].copy(), env.w[e].copy(), env.last[e].copy()
        np.testing.assert_allclose(rb.obs(est), o[e, :14], rtol=1e-6, atol=1e-6)
