"""rl/: the parts the pipeline's claims rest on, each against its reference."""

import json
import math
from pathlib import Path

import numpy as np

from balance.servo import MACHINE_VDC, RPM, Servo, load, with_vdc
from rl.cascade import drive_step
from rl.crng import normals
from rl.disturb import FAMILIES, draw, series
from rl.forcing import apply
from rl.frontier import curve, wilson
from rl.teacher import DEMOTE, PROMOTE, STEP, WINDOW, Teacher

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def test_cascade_is_the_servo_model():
    """rl/cascade.py drive_step on one uncoupled drive (M⁻¹ diagonal, no gravity) = balance/servo.py Servo's α_cmd
    (F5 acc = 0, the speed cap) applied to a shaft of inertia J0/ρ, step for step."""
    p, fixed = load()
    q = with_vdc(p, fixed, MACHINE_VDC)
    dw, acc_t, brk_t = q["dq"]
    n, j0, rho, h = 16.0, fixed["j0"], 0.6, q["dt"]
    minv = np.eye(6) * rho / (n * n * j0)  # the crank's q̈ = ρ·α/N for τ = N·J0·α
    sv = Servo(q, 0.0, td=0.0)
    sv.command(0.0, 3.0, 3000, 0)  # motor rad: a jump the ceiling and the speed cap both bind on
    qc, qd, qdd = np.zeros(6), np.zeros(6), np.zeros(6)
    th, om = 0.0, 0.0
    r = np.full(6, 3.0 / n)
    worst = 0.0
    for i in range(3000):
        a = sv.step(i * h, th, om) * rho
        om += a * h
        th += om * h
        drive_step(qc, qd, qdd, r, h, q["kp"], q["kv"], 3000 * RPM, q["amax"], dw, np.asarray(acc_t), np.asarray(brk_t), minv,
                   np.zeros(6), n, j0)
        worst = max(worst, abs(qc[0] * n - th))
    assert abs(th - 3.0) < 1e-3 and worst < 1e-9


def test_counter_rng_replays_from_any_step():
    keys = np.array([7, 2**60 + 3], np.uint64)
    a = normals(keys, 5, 3, 2, np.empty((2, 3, 2)))
    b = normals(keys, 0, 8, 2, np.empty((2, 8, 2)))
    assert np.array_equal(a, b[:, 5:8])
    z = normals(np.arange(100, dtype=np.uint64), 0, 2000, 2, np.empty((100, 2000, 2)))
    assert abs(z.mean()) < 0.01 and abs(z.std() - 1) < 0.01


def test_forcing_kernel_is_the_series():
    """rl/forcing.py (the env's per-substep force) = rl/disturb.py series (the oracle's), tick by tick, impulses aside."""
    lv = draw(np.random.default_rng(1), 8, 1.0, 2.0)
    lv.imp_t[:] = np.inf
    rate, per, sub = 800.0, 8, 2
    acc, _ = series(lv, rate, 2.0)
    mass, k = np.full(8, 0.046), np.full(8, 0.4)
    ou = np.zeros((8, 2))
    for step in range(20):
        F = apply(lv, np.full(8, step * per), per, sub, 1 / rate, ou, mass, k, np.empty((8, per * sub, 3)))
        a_h = F[:, ::sub, :2] / (mass * (1 + k))[:, None, None] * 1e3
        np.testing.assert_allclose(a_h, acc[:, step * per:(step + 1) * per, :2], rtol=1e-9, atol=1e-6)


def _teacher(mc):
    lv = draw(np.random.default_rng(0), len(mc), 1.0)
    return Teacher(lv, np.c_[mc, mc], 140.0, seed=0)


def test_teacher_never_plays_the_held_out_family():
    """Every source (anchor, frontier, replay, infeasible) over a bank that holds the held-out family."""
    lv = draw(np.random.default_rng(0), 400, 1.0)
    mc = np.linspace(-20, 140, 400)
    t = Teacher(lv, np.c_[mc, mc], 140.0, seed=0, hold_out=("sine",))
    bit = 1 << FAMILIES.index("sine")
    assert (lv.family & bit).any() and not (t.bank.family & bit).any()
    t.report(np.arange(64) * 4 + 1, np.zeros(64, bool), np.zeros(64), np.zeros(64))  # some played: replay draws them
    for _ in range(20):
        out, ids = t.sample(256)
        assert not (out.family & bit).any() and not out.sin_a.any(), "a held-out level was played"
        assert {i % 4 for i in ids[ids >= 0].tolist()} <= {0, 1, 2}


def test_teacher_promotes_and_demotes():
    t = _teacher(np.linspace(-20, 140, 400))
    m0 = t.m_star
    ids = np.arange(WINDOW) * 4  # frontier-sourced
    t.report(ids, np.ones(WINDOW, bool), np.full(WINDOW, 50.0), np.zeros(WINDOW))
    assert t.m_star == m0 - STEP  # success ≥ PROMOTE: harder
    t.report(ids, np.arange(WINDOW) < DEMOTE * WINDOW - 1, np.zeros(WINDOW), np.zeros(WINDOW))
    assert t.m_star == m0  # success < DEMOTE: easier again
    t.report(ids, np.arange(WINDOW) < (PROMOTE - 0.1) * WINDOW, np.zeros(WINDOW), np.zeros(WINDOW))
    assert t.m_star == m0  # between: stays


def test_plr_prefers_regret():
    t = _teacher(np.full(64, 100.0))
    ids = np.arange(64) * 4 + 1
    margin = np.full(64, 100.0)
    margin[:4] = -20.0  # four levels lost: the largest regret
    t.report(ids, margin > 0, margin, np.zeros(64))
    picks = t._replay(4000)
    assert picks is not None
    share = np.isin(picks, np.arange(4)).mean()
    assert share > 0.5  # rank-based (β 0.3) with staleness 0.3: the four dominate
    st = t.state()
    t2 = _teacher(np.full(64, 100.0))
    t2.load(st)
    a, b = t2._replay(50), t._replay(50)
    assert a is not None and b is not None and np.array_equal(a, b)  # a checkpoint resumes the teacher exactly


def test_adr_widens_and_narrows():
    from rl.teacher import ADR_STEP, ADR_WINDOW, LAM_MIN
    t = _teacher(np.full(16, 50.0))
    for _ in range(ADR_WINDOW):
        t.adr_report(0, True)
    assert math.isclose(t.lam[0], LAM_MIN + ADR_STEP)
    for _ in range(ADR_WINDOW):
        t.adr_report(0, False)
    assert math.isclose(t.lam[0], LAM_MIN)


def test_frontier_curve_bins_and_damage():
    mc = np.array([2.0, 3.0, 7.0, 15.0, 30.0, 60.0, -5.0])
    surv = np.array([0, 1, 1, 1, 1, 1, 0], float)
    margin = np.array([-1.0, 5, 6, 10, 20, 50, -12])
    fam = np.ones(7, int)
    c = curve(mc, surv, margin, fam)
    assert [b["survival"] for b in c["bins"]] == [0.5, 1.0, 1.0, 1.0, 1.0]
    assert math.isclose(c["area"], 0.9) and c["infeasible_damage_mm"] == -12.0
    lo, hi = wilson(5, 10)
    assert lo < 0.5 < hi and math.isclose(lo, 0.2366, abs_tol=1e-3)


def test_fixture_law_is_a_fit_output():
    assert {"drive", "jq", "m_q", "inertia", "plate", "kf_lag", "machine", "box"} <= set(LAW)


def _threads_env(_):
    import os

    return os.environ.get("OMP_NUM_THREADS"), os.environ.get("NUMBA_NUM_THREADS")


def test_pool_workers_run_one_thread_and_the_parent_keeps_its_env():
    import os

    from rl.pool import ONE, pool

    before = {k: os.environ.get(k) for k in ONE}
    with pool(2) as ex:
        assert set(ex.map(_threads_env, range(4))) == {("1", "1")}
    assert {k: os.environ.get(k) for k in ONE} == before


def test_regret_is_paired_and_counts_a_fall_at_most_zero():
    from rl.regret import levels_needed, paired, realized, scores

    mc = np.array([50.0, 20.0, -10.0, 80.0])
    a = {"survived": [1, 0, 0, 1], "margin": [40.0, 3.0, -30.0, 70.0]}  # a fall inside the rim counts 0, not 3
    b = {"survived": [1, 1, 0, 1], "margin": [45.0, 5.0, -20.0, 60.0]}
    np.testing.assert_array_equal(realized(np.array(a["survived"]), np.array(a["margin"])), [40.0, 0.0, -30.0, 70.0])
    d = paired(mc, a, b)
    assert d["mean"] == np.mean([5.0, 5.0, -10.0]) and d["ci"][0] <= d["mean"] <= d["ci"][1]  # the feasible levels
    assert paired(mc, b, a)["mean"] == -d["mean"]
    assert d["iqm"] == 0.0 and np.isclose(d["better"], 1 / 3) and d["better_ci"][0] <= 1 / 3 <= d["better_ci"][1]
    c = d["classes"]
    assert (c["benign"]["n"], c["benign"]["mean"], c["frontier"]["mean"], c["infeasible"]["mean"]) == (2, -2.5, 5.0, 10.0)
    s = scores(mc, np.array(a["survived"]), np.array(a["margin"]), np.ones(4), (0.0, 40.0, np.inf))
    assert s["regret"]["mean"] == np.mean([10.0, 20.0, 10.0]) and [r["n"] for r in s["regret_bins"]] == [1, 1, 2] and s["rms_classes"]["infeasible"] == 1.0
    assert levels_needed(10.0, 1.0) == 385


def test_colored_noise_is_unit_variance_and_pink_is_slow():
    from rl.colored import Colored, powerlaw

    rng = np.random.default_rng(0)
    white, pink = powerlaw(rng, (64,), 1024, 0.0), powerlaw(rng, (64,), 1024, 1.0)
    assert np.allclose(white.std(-1), 1) and np.allclose(pink.std(-1), 1)
    lag1 = lambda x: np.mean([np.corrcoef(r[:-1], r[1:])[0, 1] for r in x])  # noqa: E731
    assert abs(lag1(white)) < 0.1 and lag1(pink) > 0.5
    c = Colored(4, 6, 1.0, chunk=8)
    seq = np.stack([c.next() for _ in range(20)])  # crosses chunk ends: restarts, never runs out
    assert seq.shape == (20, 4, 6) and np.isfinite(seq).all()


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
    from rl.region import BOX, DELTA_BOX, unit

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    a = Actor([(np.zeros((6, 70)), np.zeros(6))], law=law["inputs"], hz=200, hold="foh", enc=False, action="delta")
    a.save(tmp_path / "a.json")
    kw = Actor.load(tmp_path / "a.json").env_kw()
    assert kw == {"action": "delta", "tilt": None, "hold": "foh", "policy_hz": 200, "enc": False, "expo": 1.0,
                  "obs_bias": True}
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


def test_the_drive_fit_recovers_known_corrections_delay_included(monkeypatch):
    import copy

    import rl.fit as F
    from host.rate import RATE
    from rl.excite import stream

    law = json.loads((Path(__file__).parent / "rl_law.json").read_text())
    drv = {"drive": copy.deepcopy(law["drive"]), "jq": law["jq"]}
    base = np.asarray(law["base"], float)
    seq = stream(3, 1.5, base, RATE, box=np.array([12.0, 12, 8, 4, 2.5, 0]))
    y = F.to_cranks([{"u": seq, "x": seq}], np.array(law["jq"]), base)[0]
    true = [2e-3, 0.8, 1.5, 1.3, 1.0]  # the inertia scale is pinned (rl/fit.py BOUNDS: a gauge)
    drv["drive"]["corr"] = true
    y["x"] = np.zeros_like(y["u"])
    y["x"] = F.simulate(drv, y)
    monkeypatch.setitem(F.DE, "maxiter", 30)
    monkeypatch.setattr(F, "PRIOR", 0.0)  # the synthetic runs pin every scale: no flat direction to regularize
    rep = F.fit_drive(drv, [y])
    got = [rep["corr"][k] for k in F.CORR]
    assert abs(got[0] - true[0]) <= 1e-4 and np.allclose(got[1:], true[1:], rtol=0.05), got  # one local start missed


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
    from rl.region import BOX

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
