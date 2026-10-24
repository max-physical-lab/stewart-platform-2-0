"""rl/residual.py: the residual family is the Balancer at its own rate plus the actor's residual, with full authority,
starting at the LQR exactly, and the host composes it as the env does."""

import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.obs import ACTOR as OBS_ACTOR
from rl.region import box, unit
from rl.residual import RES_SCALE, Residual, balancer, compose
from rl.teacher import Fixed

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())
BOX = box()


def env(n: int, dr: bool = False, seed: int = 0, action: str = "res") -> PoseEnv:
    e = PoseEnv(num_envs=n, law=LAW, dr=DRSpec(on=dr), seed=seed, teacher=Fixed(0.5), action=action, hold="foh", enc=False)
    e.reset(seed=seed)
    return e


def res(e: PoseEnv) -> Residual:
    assert e.res is not None
    return e.res


def test_full_authority_from_anywhere_in_the_box():
    """S = 2 boxes: from any LQR command u in the box (corners included) every box pose is one residual |a| ≤ 1 away;
    S = 1 box does not reach the far side."""
    rng = np.random.default_rng(0)
    pts = np.r_[rng.choice([-1.0, 1.0], (64, 6)), rng.uniform(-1, 1, (64, 6))]
    u, target = pts[:, None, :], pts[None, :, :]
    a = (target - u) / RES_SCALE
    assert np.abs(a).max() <= 1.0 + 1e-12
    np.testing.assert_allclose(compose(u, np.clip(a, -1, 1)), np.broadcast_to(target, a.shape), atol=1e-12)
    a1 = np.clip((target - u) / 1.0, -1, 1)
    assert np.abs(compose(u, a1, 1.0) - target).max() > 0.9  # u = +1 cannot reach −1


def test_a_zero_residual_is_the_balancer_bit_for_bit():
    """Zero residual: every tick's setpoint is clip(Balancer(t, the env's own estimate) / BOX) · BOX, the python
    Balancer replayed on the kernel's logged estimates (numba's step is the Balancer's own; level-off within 1e-12)."""
    e = env(3, dr=True)
    bal = [balancer(LAW) for _ in range(3)]
    for b in bal:
        b.reset()
    from rl.drivekern import RING

    oks = []
    for _ in range(40):
        t0 = e.tick0.copy()
        e.step(np.zeros((3, 6)))
        oks.append(res(e).log[:, :, 0].copy())
        for i in range(3):
            for j in range(e.per):
                lg = res(e).log[i, j]
                est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
                want = np.clip(unit(bal[i]((int(t0[i]) + j) * e.tick, est)), -1, 1) * BOX
                got = e.ring[i, (int(t0[i]) + j) % RING] - e.base
                np.testing.assert_allclose(got, want, rtol=0, atol=1e-12 if not est["ok"] else 1e-13)
    assert np.any(oks) and not np.all(oks)  # both branches ran (no estimate before the first frames)


def test_a_fresh_residual_actor_plays_the_lqr_exactly():
    """The zero-initialised head (rl/sb3.py zero_head): the deployed actor outputs exactly 0, so its rollout equals the
    zero-residual one (the LQR at its native rate) bit for bit, on the same draws."""
    from rl.policy import Actor
    from rl.sb3 import AsymPolicy, actor_weights, zero_head

    a, b = env(4, dr=True, seed=3), env(4, dr=True, seed=3)
    p = AsymPolicy(a.single_observation_space, a.single_action_space, lambda _: 3e-4, n_actor=OBS_ACTOR, pi=(32, 32), vf=(32, 32),
                   log_std_init=float(np.log(0.05)))
    zero_head(p)
    act = Actor(*actor_weights(SimpleNamespace(policy=p)), law=LAW["inputs"], action="res", hold="foh", enc=False)
    oa, ob = a._obs(np.arange(4)), b._obs(np.arange(4))
    for _ in range(30):
        x = act(oa.astype(np.float64))
        assert not x.any()
        oa, ra, *_ = a.step(x)
        ob, rb, *_ = b.step(np.zeros((4, 6)))
        np.testing.assert_array_equal(oa, ob)
        np.testing.assert_array_equal(ra, rb)
    np.testing.assert_array_equal(a.ring, b.ring)
    assert not any(x.any() for x in p.action_net.parameters())


@pytest.mark.parametrize("family", ["res", "res_aw"])
def test_env_and_host_compose_alike_through_the_clip(family):
    """End to end: one actor (a constant head), the env's per-tick estimates through RLResidual (python Balancer):
    every tick's setpoint and the actor's aux view (u, w) agree, including steps the shield clips (res_aw: its
    anti-windup resets the tilt state there, in the kernel and in the Balancer alike)."""
    from rl.drivekern import RING
    from rl.policy import Actor, RLPose
    from rl.residual import RLResidual

    e = env(1, action=family)
    act = Actor([(np.zeros((6, 70)), np.zeros(6))], law=LAW["inputs"], action=family, hold="foh", enc=False,
                hz=int(round(1 / (e.tick * e.per))))
    pol = RLResidual(act, 1 / e.tick, LAW)
    assert pol.per == e.per
    with pytest.raises(RuntimeError):
        RLPose(act, 1 / e.tick, LAW)
    outs = [np.array([0.2, -0.1, 0.05, 0.3, -0.2, 0.0])] * 6 + [np.array([1.0, 1.0, 1.0, 1.0, 1.0, 0.0])] * 2
    for out in outs:
        t0 = int(e.tick0[0])
        e.step(out[None])
        act.layers = [(np.zeros((6, 70)), out)]
        host = []
        for j in range(e.per):
            lg = res(e).log[0, j]
            est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
            host.append(pol((t0 + j) * e.tick, est))
        np.testing.assert_allclose(e.ring[0, (t0 + np.arange(e.per)) % RING] - e.base, np.array(host), rtol=0, atol=1e-9)
        np.testing.assert_allclose(res(e).aux([0])[0], pol.aux(), rtol=0, atol=1e-12)
    assert res(e).charge[0] > 0  # the last step was clipped


def vf_params(policy) -> list:
    return list(policy.mlp_extractor.vf.parameters())


def test_the_critic_warms_up_with_the_actor_frozen():
    """critic_warmup: value-only updates (rl/overlap.py): the actor's parameters and σ do not move, the critic's do."""
    import torch as th

    from rl.overlap import OverlapPPO, actor_params
    from rl.sb3 import AsymPolicy, Vec, zero_head

    th.manual_seed(0)
    vec = Vec(env(4))
    m = OverlapPPO(AsymPolicy, vec, n_steps=8, batch_size=16, n_epochs=2, learning_rate=1e-3, seed=0, device="cpu",
                   policy_kwargs={"pi": (16, 16), "vf": (16, 16), "log_std_init": float(np.log(0.05)), "n_actor": OBS_ACTOR})
    zero_head(m.policy)
    m.critic_warmup = 1e9
    pi0 = [x.detach().clone() for x in actor_params(m.policy)]
    vf0 = [x.detach().clone() for x in vf_params(m.policy)]
    m.learn_overlapped(64)
    assert all(th.equal(x, y) for x, y in zip(pi0, actor_params(m.policy)))
    assert any(not th.equal(x, y) for x, y in zip(vf0, vf_params(m.policy)))
    assert all(x.requires_grad for x in actor_params(m.policy))


def test_cone_is_the_hosts_balancer_with_no_box():
    """"cone" (the host's Balance mode today): every tick's setpoint is the Balancer's pose under the certified cone,
    unclipped (beyond the box when it tilts), and it refuses a residual."""
    from rl.drivekern import RING
    from rl.residual import cone_cap

    e = env(2, dr=True, seed=5, action="cone")
    bal = [balancer(LAW, "cone") for _ in range(2)]
    assert bal[0].spec.tilt_max == cone_cap(LAW["ball"], float(bal[0].c[2]), 12.0) < 12.0
    for b in bal:
        b.reset()
    beyond = False
    for _ in range(80):
        t0 = e.tick0.copy()
        e.step(np.zeros((2, 6)))
        for i in range(2):
            for j in range(e.per):
                lg = res(e).log[i, j]
                est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
                want = bal[i]((int(t0[i]) + j) * e.tick, est)
                got = e.ring[i, (int(t0[i]) + j) % RING] - e.base
                np.testing.assert_allclose(got[:5], want[:5], rtol=0, atol=1e-9)
                beyond |= bool((np.abs(got[:5]) > box()[:5] + 1e-9).any())
    assert beyond  # it went where the box would have clipped it
    with pytest.raises(ValueError):
        e.step(np.full((2, 6), 0.1))


def test_a_yaw_off_by_float_noise_is_no_overshoot():
    """The region holds yaw at home (half-width 0): `unit` gives it 0 boxes (not a division by 0), so the env's charge
    for the plate past the region (rl/env.py) is 0 for yaw noise."""
    from rl.region import cert

    off = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 1e-9])
    assert box()[5] == 0
    assert unit(np.maximum(np.abs(off) - cert(), 0.0)).sum() == 0.0


def test_antiwindup_feeds_back_the_lqrs_own_command_not_the_residual():
    """res_aw: where the box does not clip the LQR's own tilt (anti-windup acts on the tilt alone), a residual (even
    one the shield clips) leaves the Balancer's state alone: res_aw plays exactly as res (the residual stays additive)."""
    a, b = env(2, seed=7, action="res"), env(2, seed=7, action="res_aw")
    r = np.array([[0.2, -0.15, 0.05, 0.2, -0.2, 0.0], [1.0, -1.0, 0.0, 0.0, 0.0, 0.0]])  # env 1: translation the box cuts
    for _ in range(12):
        a.step(r)
        b.step(r)
        assert np.abs(res(a).u[:, 3:5]).max() < 1.0  # the LQR's own tilt inside the box throughout
    np.testing.assert_array_equal(a.ring, b.ring)
    assert res(a).charge[1] > 0  # the second env's residual was clipped
