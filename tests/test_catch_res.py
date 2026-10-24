"""rl/catchres.py (G2 arm R): the residual's families, a zero residual is the planner through the shield, the imitate mode's labels."""

import json
from pathlib import Path

import numpy as np

from rl.catchenv import RATE, SPAN
from rl.catchobs import ACTOR, CRITIC
from rl.catchres import AUX, RES, TAU, next_d

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def test_residual_families():
    a = np.full((1, 6), 0.5)
    d = np.zeros((1, 6))
    for _ in range(3):
        d = next_d(d, a, "rate", 100.0)
    assert np.allclose(d, 3 * 0.5 * RATE / 100.0 * SPAN)  # an integrator
    for _ in range(1000):
        d = next_d(d, a, "rate", 100.0)
    assert np.allclose(d, RES * SPAN)  # clipped at full reach
    e = np.zeros((1, 6))
    for _ in range(200):
        e = next_d(e, a, "ema", 100.0)
    assert np.allclose(e, 0.5 * RES * SPAN, rtol=1e-6)  # relaxes to a·RES·SPAN
    for _ in range(int(10 * TAU * 100)):
        e = next_d(e, np.zeros((1, 6)), "ema", 100.0)
    assert np.abs(e).max() < 1e-3 * RES * SPAN.max()  # a = 0: back to the planner


def test_zero_residual_is_the_planner_through_the_shield():
    from rl.catchres import ResEnv
    from rl.dr import DRSpec

    env = ResEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=0)
    o, _ = env.reset(seed=0)
    assert o.shape == (2, ACTOR + AUX + CRITIC)
    for _ in range(25):
        o, _, _, _, _ = env.step(np.zeros((2, 6)))
        assert np.array_equal(env.d, np.zeros((2, 6)))  # the shield's clip of the planner's pose is never carried as a residual
        assert np.allclose(env.u, env.shield.project(env.p_last)[0])
        assert np.allclose(o[:, ACTOR:ACTOR + 6], (env.p_last - env.wait) / SPAN)


def test_imitate_labels_and_who_drives():
    from rl.catchres import ResEnv
    from rl.dr import DRSpec

    env = ResEnv(num_envs=2, law=LAW, dr=DRSpec(on=False), seed=1, imitate=True)
    env.reset(seed=1)
    for _ in range(10):
        u0 = env.u.copy()
        a = np.array([[np.nan] * 6, [0.0] * 6])
        _, _, _, _, info = env.step(a)
        lab = info["label"]
        assert lab.shape == (2, 6) and (np.abs(lab) <= 1).all() and (lab[:, 5] == 0).all()
        want = env.shield.project(np.clip(u0 + lab * (RATE / env.hz) * SPAN, env.wait - SPAN, env.wait + SPAN))[0]
        assert np.allclose(env.u[0], want[0])  # NaN row: the planner's label executed
        assert np.allclose(env.u[1], env.shield.project(np.clip(u0, env.wait - SPAN, env.wait + SPAN))[0][1])  # zero row: held


def test_colored_noise():
    from rl.colored import Colored

    for beta, lag1 in ((1.0, (0.4, 0.9)), (0.0, (-0.15, 0.15))):
        c = Colored(8, 6, beta, 512, seed=0)
        x = np.array([c.sample(np.zeros(8, bool)) for _ in range(500)])
        r = np.mean([np.corrcoef(x[:-1, e, k], x[1:, e, k])[0, 1] for e in range(8) for k in range(6)])
        assert abs(x.std() - 1.0) < 0.1 and lag1[0] < r < lag1[1]
    starts = np.zeros(8, bool)
    starts[3] = True
    t = c.t.copy()
    c.sample(starts)
    assert c.t[3] == 1 and (np.delete(c.t, 3) == np.delete(t, 3) + 1).all()  # a new episode draws a new sequence
