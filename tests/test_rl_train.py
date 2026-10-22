"""rl/: the training side's parts (reward terms, exploration, actor, teacher mix, profiles), each against its reference."""

import json
from pathlib import Path

import numpy as np

from rl.disturb import draw
from rl.teacher import Teacher

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())

def test_default_reward_is_alive_wear_shield_and_new_terms_are_penalties():
    from rl.reward import TERMS, Reward

    rng = np.random.default_rng(0)
    e, load, clip = rng.uniform(0, 140, 64), rng.uniform(0, 1, 64), rng.uniform(0, 2, 64)
    v, da = rng.normal(0, 300, (64, 2)), rng.normal(0, 0.1, (64, 6))
    t = Reward()(e, v, load, clip, da, 140.0, 0.01)
    old = 1.0 * (0.5 + 0.5 * np.exp(-(e / 20.0) ** 2 / 2)) - 0.2 * load - 0.5 * clip
    assert t.shape == (len(TERMS), 64) and np.allclose(t.sum(0), old)
    w = Reward(precision=1.0, speed=1.0, rate=0.25)(e, v, load, clip, da, 140.0, 0.01)
    k = {n: w[i] for i, n in enumerate(TERMS)}
    assert np.allclose(k["precision"], -(e / 140.0) ** 2)
    assert np.all(k["speed"] <= 0) and np.allclose(k["rate"], -0.25 * (da * da).sum(1) * 0.01)


def test_std_floor_clamps_only_below():
    import torch as th

    from rl.overlap import floor_std

    class P:
        use_sde = False
        log_std = th.nn.Parameter(th.log(th.tensor([0.01, 0.1, 0.5])))

    floor_std(P, 0.05)
    assert np.allclose(P.log_std.exp().detach().numpy(), [0.05, 0.1, 0.5])
    floor_std(P, None)
    assert np.allclose(P.log_std.exp().detach().numpy(), [0.05, 0.1, 0.5])


def test_caps_at_zero_is_sb3_ppo_and_its_terms_are_logged():
    import copy

    import torch as th
    from stable_baselines3 import PPO
    from stable_baselines3.common.callbacks import CallbackList
    from stable_baselines3.common.env_util import make_vec_env

    from rl import caps

    m = PPO("MlpPolicy", make_vec_env("Pendulum-v1", n_envs=2, seed=0), n_steps=32, batch_size=16, n_epochs=2, seed=0)
    _, cb = m._setup_learn(64, CallbackList([]))
    env = m.get_env()
    assert env is not None
    m.collect_rollouts(env, cb, m.rollout_buffer, m.n_steps)
    pol, opt, buf = copy.deepcopy(m.policy.state_dict()), copy.deepcopy(m.policy.optimizer.state_dict()), copy.deepcopy(m.rollout_buffer)
    np.random.seed(1)
    m.train()
    ref = [p.detach().clone() for p in m.policy.parameters()]
    m.policy.load_state_dict(pol)
    m.policy.optimizer.load_state_dict(opt)
    m.rollout_buffer, m._n_updates = buf, 0
    np.random.seed(1)
    caps.train(m, {"lt": 0.0, "ls": 0.0})
    assert all(th.equal(a, b) for a, b in zip(ref, m.policy.parameters()))
    assert m.logger.name_to_value["train/caps_t"] > 0 and m.logger.name_to_value["train/caps_s"] > 0


def test_an_actor_carries_its_env_and_the_delta_family_deploys_off_the_reads(tmp_path):
    import pytest

    from rl.policy import Actor, RLPose
    from rl.region import DELTA_BOX, box, unit

    BOX = box()

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    a = Actor([(np.zeros((6, 70)), np.zeros(6))], law=law["inputs"], hz=200, hold="foh", enc=False, action="delta")
    a.save(tmp_path / "a.json")
    kw = Actor.load(tmp_path / "a.json").env_kw()
    assert kw == {"action": "delta", "tilt": None, "hold": "foh", "policy_hz": 200, "enc": False, "expo": 1.0,
                  "obs_bias": True, "pivot_frame": False}
    with pytest.raises(RuntimeError, match="pose and delta"):
        RLPose(Actor([(np.zeros((6, 70)), np.zeros(6))], law=law["inputs"], action="rate"), 800.0, law)
    out = np.array([0.6, -1.0, 0.2, 1.0, -0.4, 0.0])  # the actor's (clipped) action
    pol = RLPose(Actor([(np.zeros((6, 70)), out)], law=law["inputs"], action="delta"), 800.0, law)
    pose = np.array([3.0, -2.0, 1.0, 0.5, -1.5, 0.0])  # the reads' pose off the base (mm, deg)
    pol.see((pose, np.full(6, 0.01)))
    est = {"ok": False}
    sp = pol(0.0, est)
    want = np.clip(unit(pose) + out * DELTA_BOX, -1, 1)
    np.testing.assert_allclose(sp, want * BOX, atol=1e-12)  # held (zoh) for the step, as rl/env.py
    np.testing.assert_allclose(pol.acts[-1], want)  # the executed action: the setpoint in boxes


def test_a_mix_of_one_source_draws_only_it():
    lv = draw(np.random.default_rng(0), 64, np.full(64, 0.5), 10.0)
    mc = np.c_[np.zeros(64), np.linspace(-20, 120, 64)]
    t = Teacher(lv, mc, 140.0, seed=0, mix={"anchor": 0, "frontier": 0, "replay": 0, "infeasible": 0, "uniform": 1})
    _, ids = t.sample(500)
    assert (ids >= 0).all() and (ids % 4 == 3).all() and len(np.unique(ids // 4)) > 50  # uniform over the pool
    t = Teacher(lv, mc, 140.0, seed=0, mix={"anchor": 0, "frontier": 0, "replay": 0, "infeasible": 1})
    _, ids = t.sample(200)
    assert (ids % 4 == 2).all() and (mc[ids // 4, 1] < 0).all()  # no held-out family: the pool is the bank


def test_std_anneal_is_linear_then_held():
    import torch as th

    from rl.overlap import anneal_std

    class P:
        log_std = th.nn.Parameter(th.zeros(6))

    for t, want in ((0, 0.25), (15_000_000, 0.14), (30_000_000, 0.03), (60_000_000, 0.03)):
        anneal_std(P, (0.25, 0.03, 30e6), t)
        assert np.allclose(P.log_std.exp().detach().numpy(), want)


def test_expo_maps_the_action_and_deploys_the_same():
    from rl.policy import Actor, RLPose, expo
    from rl.region import box

    BOX = box()

    a = np.array([-1.0, -0.5, 0.0, 0.25, 0.5, 1.0])
    np.testing.assert_allclose(expo(a, 2.0), [-1.0, -0.25, 0.0, 0.0625, 0.25, 1.0])
    assert expo(a, 1.0) is a
    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    pol = RLPose(Actor([(np.zeros((6, 70)), a)], law=law["inputs"], action="pose", enc=False, expo=3.0), 800.0, law)
    np.testing.assert_allclose(pol(0.0, {"ok": False}), expo(a, 3.0) * BOX)


def sd(policy, x):
    import torch as th

    d = policy.get_distribution(x).distribution
    assert isinstance(d, th.distributions.Normal)
    return d.stddev


def test_the_std_head_is_state_dependent_clamped_and_trained():
    import gymnasium as gym
    import torch as th

    from rl.obs import ACTOR
    from rl.sb3 import STD_HEAD, AsymPolicy

    obs = gym.spaces.Box(-np.inf, np.inf, (ACTOR + 33,), np.float32)
    act = gym.spaces.Box(-1, 1, (6,), np.float32)
    p = AsymPolicy(obs, act, lambda _: 1e-3, pi=[32, 32], vf=[32, 32], act="relu", std_head=True, log_std_init=np.log(0.25))
    assert any(q is p.log_std_net.weight for g in p.optimizer.param_groups for q in g["params"])
    x = th.randn(64, ACTOR + 33)
    s = sd(p, x)
    assert th.allclose(s, th.full_like(s, 0.25), atol=1e-5)  # starts at log_std_init everywhere
    with th.no_grad():
        p.log_std_net.weight.normal_(0, 5.0)
    s = sd(p, x)
    assert s.std() > 0 and s.min() >= STD_HEAD[0] - 1e-6 and s.max() <= STD_HEAD[1] + 1e-6
    q = AsymPolicy(obs, act, lambda _: 1e-3, pi=[32, 32], vf=[32, 32], act="relu")  # default: SB3's state-independent σ
    assert not hasattr(q, "log_std_net")


def test_obs_bias_off_zeroes_the_filters_bias_only():
    from rl.dr import DRSpec
    from rl.env import PoseEnv
    from rl.teacher import Fixed

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    on, off = (PoseEnv(num_envs=8, law=law, dr=DRSpec(on=False), seed=2, teacher=Fixed(0.5), obs_bias=b) for b in (True, False))
    for e in (on, off):
        e.reset(seed=2)
    for _ in range(40):
        a = np.full((8, 6), 0.2)
        o1, *_ = on.step(a)
        o0, *_ = off.step(a)
    assert np.abs(o1[:, 4:6]).max() > 0 and (o0[:, 4:6] == 0).all()
    np.testing.assert_array_equal(np.delete(o1, [4, 5], 1), np.delete(o0, [4, 5], 1))  # nothing else differs


def test_profile_refuses_an_unbuilt_backend():
    """The gpu profile names the MJX backend, which is not built: resolve refuses it rather than run one CPU thread."""
    import pytest

    from rl.profiles import resolve

    assert resolve("oscar")["backend"] == "cpu"
    with pytest.raises(NotImplementedError):
        resolve("gpu")
