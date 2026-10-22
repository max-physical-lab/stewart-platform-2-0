"""rl/gain.py: gains per env in the residual family's Balancer; the LQR's gains are lqr_native bit for bit, another
env's gains do not leak, and the host Balancer with the same gains (and caps) commands the same setpoints."""

import json
from pathlib import Path

import numpy as np

from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.gain import TILT_MAX, Gains, Knobs, calibrate
from rl.region import box, unit
from rl.residual import Residual, balancer
from rl.teacher import Fixed

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def env(n: int, seed: int = 0) -> PoseEnv:
    e = PoseEnv(num_envs=n, law=LAW, dr=DRSpec(), seed=seed, teacher=Fixed(0.5), action="res", hold="foh", enc=False)
    e.reset(seed=seed)
    return e


def res(e: PoseEnv) -> Residual:
    assert e.res is not None
    return e.res


def test_the_lqrs_gains_are_lqr_native_and_gains_stay_in_their_env():
    """Gains(K_LQR) plays the zero residual bit for bit; env 1 on 1.5·K_LQR changes env 1 only."""
    K0 = balancer(LAW).K
    a, b, c = env(2), env(2), env(2)
    pa, pc = Gains(a, [K0]), Gains(c, [K0, 1.5 * K0], n=1)
    for _ in range(30):
        a.step(pa(np.zeros((2, 70))))
        b.step(np.zeros((2, 6)))
        c.ids[:] = [0, 1]  # Fixed's levels carry no task: env i plays Ks[i]
        c.step(pc(np.zeros((2, 70))))
    np.testing.assert_array_equal(a.ring, b.ring)
    np.testing.assert_array_equal(c.ring[0], b.ring[0])
    assert np.abs(c.ring[1] - b.ring[1]).max() > 1e-3


def test_the_host_balancer_with_the_gains_commands_the_envs_setpoints():
    """The deploy: balancer(law) with K set, replayed on the env's logged estimates, gives every tick's setpoint."""
    from rl.drivekern import RING

    K = balancer(LAW).K * np.array([1.3, 0.8, 1.1, 0.9])
    e = env(1, seed=4)
    pol, bal = Gains(e, [K]), balancer(LAW)
    bal.K = K
    bal.reset()
    for _ in range(40):
        t0 = int(e.tick0[0])
        e.step(pol(np.zeros((1, 70))))
        for j in range(e.per):
            lg = res(e).log[0, j]
            est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
            want = np.clip(unit(bal((t0 + j) * e.tick, est)), -1, 1) * box()
            np.testing.assert_allclose(e.ring[0, (t0 + j) % RING] - e.base, want, rtol=0, atol=1e-12)


def test_the_noise_moves_the_command_by_the_target():
    """calibrate: ν whose log-gain perturbations move w = −K·z by the target fraction of w_cap RMS on the LQR's z."""
    e, keep = env(8, seed=1), []
    K0, w_cap = balancer(LAW).K, balancer(LAW).w_cap
    pol = Gains(e, [K0], keep=keep)
    for _ in range(60):
        e.step(pol(np.zeros((8, 70))))
    z = np.concatenate(keep)
    assert len(z) > 100
    nu = calibrate(K0, z, w_cap, 0.1)
    d = np.random.default_rng(5).standard_normal((256, 4))
    dw = np.stack([z @ (K0 * np.expm1(nu * di)) for di in d])
    assert abs(np.sqrt(np.mean(dw ** 2)) / w_cap / 0.1 - 1) < 0.2  # 8 calibration draws vs 256 here


def test_the_caps_deploy_as_the_host_balancer_and_the_tilt_cap_stops_at_12():
    """--caps: θ[4:6] scale tilt_max and slew (tilt capped at TILT_MAX); the env's Balancer on rows(θ) commands what
    deploy(θ) (the host's Balancer) commands; θ = 0 is the LQR's row."""
    from rl.drivekern import RING
    from rl.residual import ctl_row

    kn = Knobs(LAW, True)
    np.testing.assert_array_equal(kn.rows([np.zeros(6)])[1][0], ctl_row(balancer(LAW)))
    assert kn.spec([0, 0, 0, 0, 5.0, 0])["tilt_max"] == TILT_MAX
    th = np.array([0.2, -0.1, 0.1, 0.0, np.log(0.5), np.log(0.4)])  # a tight cap and slew, so both bind
    K, C = kn.rows([th])
    e, bal = env(1, seed=4), kn.deploy(th)
    pol = Gains(e, K, ctl=C)
    bal.reset()
    hit = 0
    for _ in range(40):
        t0 = int(e.tick0[0])
        e.step(pol(np.zeros((1, 70))))
        for j in range(e.per):
            lg = res(e).log[0, j]
            est = {"ok": bool(lg[0]), "pos": lg[1:3].copy(), "vel": lg[3:5].copy(), "bias": lg[5:7].copy(), "sigma": 0.0}
            want = np.clip(unit(bal((t0 + j) * e.tick, est)), -1, 1) * box()
            np.testing.assert_allclose(e.ring[0, (t0 + j) % RING] - e.base, want, rtol=0, atol=1e-12)
            hit += bool(lg[0]) and abs(np.linalg.norm(bal.w) - bal.w_cap) < 1e-9
    assert hit > 0  # the slew cap bound
