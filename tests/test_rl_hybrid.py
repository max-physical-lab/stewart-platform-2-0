"""rl/hybrid: the surrogate's ported parts reproduce the real step (the drive's cranks, the Balancer's state, the
filter's expected tilt), and its one-step crank Jacobian is the real env's (central differences, replicated groups)."""

import json
from pathlib import Path

import numpy as np

from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.hybrid.gate import G, probe
from rl.hybrid.surrogate import Surrogate, start
from rl.wm.collect import Spread

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def env(n: int, seed: int) -> PoseEnv:
    e = PoseEnv(n, LAW, dr=DRSpec(), seed=seed, teacher=Spread(0.2, 0.6), action="res", hold="foh", enc=False)
    e.reset(seed=seed)
    for _ in range(20):
        e.step(np.zeros((n, 6)))
    return e


def test_the_drive_and_balancer_ports_are_the_real_step():
    import torch as th

    e = env(4, 1)
    sur = Surrogate(e)
    a = 0.05 * np.random.default_rng(1).standard_normal((4, 6))
    pre = sur.capture(e)
    e.step(a)
    nx = sur.step(start(pre), th.as_tensor(a), sur.exo(e, pre))
    post = sur.capture(e)
    for k, tol in (("q", 1e-12), ("qd", 1e-9), ("st", 1e-6), ("expd", 1e-12)):
        np.testing.assert_allclose(nx[k].detach().numpy(), post[k], rtol=0, atol=tol, err_msg=k)


def test_the_one_step_crank_jacobian_is_the_envs():
    e = env(G * 2, 2)
    from rl.hybrid.fd import replicate

    replicate(e, np.arange(2) * G, G)
    r = probe(e, Surrogate(e), 2, 1e-3, 1, e.rng)
    fd, sur = r["fd"]["q"][0], r["sur"]["q"][0]
    cos = (fd * sur).sum((1, 2)) / (np.linalg.norm(fd, axis=(1, 2)) * np.linalg.norm(sur, axis=(1, 2)))
    assert (cos > 0.999).all()
    np.testing.assert_allclose(np.linalg.norm(sur, axis=(1, 2)) / np.linalg.norm(fd, axis=(1, 2)), 1, atol=1e-3)
