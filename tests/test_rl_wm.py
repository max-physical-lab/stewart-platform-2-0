"""rl/wm: the world model's data (state, forcing, context, windows inside episodes) and its fit."""

import json
from pathlib import Path

import numpy as np
import torch as th

from rl.dr import DRSpec
from rl.env import PoseEnv
from rl.wm.collect import LQRDelta, Spread, collect
from rl.wm.fit import batch, loss, windows
from rl.wm.model import WM
from rl.wm.state import BALL_XY, C_DIM, S_DIM

LAW = json.loads((Path(__file__).parent / "rl_law.json").read_text())


def test_windows_never_cross_an_episode_end():
    T, B, k = 50, 3, 8
    d = {"term": np.zeros((T, B), bool), "trunc": np.zeros((T, B), bool)}
    d["term"][10, 0], d["trunc"][30, 2] = True, True
    for t, e in windows(d, k):
        done = d["term"][t:t + k, e] | d["trunc"][t:t + k, e]
        assert not done[:-1].any()  # only the last step may end it
    assert len(windows(d, k)) == 3 * (T - k + 1) - k + 1 - k + 1  # the windows with an end inside them, gone


def test_the_collected_state_is_the_envs_and_the_model_fits_it():
    """collect: states, forcing, context of the right size, the ball's xy as the env's truth; a few hundred WM steps
    lower the 8-step loss on the same windows."""
    env = PoseEnv(4, LAW, dr=DRSpec(), seed=0, teacher=Spread(0.3, 0.6), action="delta", hold="foh", enc=False)
    d = collect(env, LQRDelta(env), 60, 0.1, np.random.default_rng(0))
    assert d["s"].shape == (61, 4, S_DIM) and d["ctx"].shape == (60, 4, C_DIM) and d["F"].shape == (60, 4, 3)
    np.testing.assert_allclose(d["s"][-1, :, BALL_XY] * 100, env._truth(np.arange(4))[0], atol=1e-3)
    assert np.abs(d["F"]).max() > 0  # the levels push
    th.manual_seed(0)
    st = windows(d, 8)
    live = ~(d["term"] | d["trunc"])
    s, s1 = d["s"][:-1][live], d["s"][1:][live]
    wm = WM(th.as_tensor(s), th.as_tensor(s1 - s), th.as_tensor(d["F"][live]), th.as_tensor(d["ctx"][live]), (64, 64))
    b = batch(d, st, 8, th.device("cpu"))
    opt = th.optim.Adam(wm.parameters(), lr=1e-3)
    first = float(loss(wm, b))
    for _ in range(300):
        L = loss(wm, b)
        opt.zero_grad()
        L.backward()
        opt.step()
    assert float(loss(wm, b)) < 0.3 * first


def test_the_stream_is_continuous_and_the_extra_reward_is_the_envs():
    """Stream: chunks joined on their shared state, windows across them, capped; extra(): the precision term from the
    stored ball xy equals rl/reward.py's on the same distance."""
    from rl.reward import Reward
    from rl.wm.replay import Stream, extra

    env = PoseEnv(2, LAW, dr=DRSpec(), seed=1, teacher=Spread(0.2, 0.4), action="delta", hold="foh", enc=False)
    pol, rng, st = LQRDelta(env), np.random.default_rng(1), Stream(cap=25)
    for _ in range(3):
        st.append(collect_on(env, pol, 10, rng))
    assert st.d is not None and len(st.d["r"]) == 25 and len(st.d["s"]) == 26
    assert len(windows(st.d, 20))  # windows longer than one chunk
    d = st.d
    e = np.linalg.norm(d["s"][1:, :, BALL_XY] * 100, axis=-1)
    want = Reward(precision=1.0)(e[0], np.zeros((2, 2)), np.zeros(2), np.zeros(2), np.zeros((2, 6)), 140.0, 0.01)[1]
    live = ~(d["term"][0] | d["trunc"][0])
    np.testing.assert_allclose(extra(d, {"precision": 1.0})[0][live], want[live], rtol=1e-5)


def collect_on(env, pol, steps, rng):
    """rl.wm.collect's record, continuing the env where it is (no reset): a stream chunk."""
    from rl.wm.loop import rollout

    class Noisy:
        def __call__(self, obs):
            return pol(obs) + 0.1 * rng.standard_normal((env.num_envs, 6))

        def reset(self, idx):
            pol.reset(idx)
    return rollout(env, Noisy(), steps)


def test_the_analytic_reward_is_the_envs():
    """rl/wm/reward.py on recorded (s_t, a_t, s_{t+1}) equals rl/env.py's r2 reward (wear off: the drives' load is not in
    the state) wherever the plate stays in the region."""
    from rl.reward import Reward
    from rl.wm.reward import R2, analytic

    w = {**R2, "wear": 0.0}
    env = PoseEnv(4, LAW, dr=DRSpec(), seed=2, teacher=Spread(0.3, 0.8), action="delta", hold="foh", enc=False, reward=w)
    d = collect_on(env, LQRDelta(env), 40, np.random.default_rng(2))
    s, a = th.as_tensor(d["s"]), th.as_tensor(d["a"])
    got = analytic(s[:-1], a, s[1:], Reward(**w)).numpy()
    live = ~(d["term"] | d["trunc"])
    diff = (d["r"] - got)[live]
    assert np.percentile(np.abs(diff), 90) < 1e-5  # exact (float32) on the steps the plate stays in the region
    assert diff.max() < 1e-5  # elsewhere the env charges more: the plate past the region (the learned head's part)


def test_the_residual_familys_state_and_analytic_reward_are_the_envs():
    """--family res: the state's last residual is the clipped action the env took, its u the Balancer's; analytic_res
    on recorded steps equals the env's r2 (wear off) where nothing is cut by the box or the region (else the env charges
    more: the r head's part); extra(res=True)'s rate is the env's."""
    from rl.reward import Reward
    from rl.wm.collect import Zero
    from rl.wm.replay import extra
    from rl.wm.reward import R2, analytic_res
    from rl.wm.state import RES_DIM, RES_R, RES_U, state

    w = {**R2, "wear": 0.0}
    env = PoseEnv(4, LAW, dr=DRSpec(), seed=3, teacher=Spread(0.3, 0.8), action="res", hold="foh", enc=False, reward=w)
    env.reset(seed=3)
    assert state(env).shape == (4, S_DIM + RES_DIM)
    d = collect_on(env, Zero(env), 40, np.random.default_rng(3))
    live = ~(d["term"] | d["trunc"])
    np.testing.assert_array_equal(d["s"][1:, :, RES_R][live], np.clip(d["a"], -1, 1)[live].astype(np.float32))
    assert env.res is not None
    np.testing.assert_array_equal(d["s"][-1, :, RES_U], env.res.u.astype(np.float32))
    s, a = th.as_tensor(d["s"]), th.as_tensor(d["a"])
    got = analytic_res(s[:-1], a, s[1:], Reward(**w)).numpy()
    diff = (d["r"] - got)[live]
    assert np.percentile(np.abs(diff), 50) < 1e-5 and diff.max() < 1e-5
    d0 = {**d, "r": np.zeros_like(d["r"])}
    w_rate = {"rate": 0.25}
    want = -0.25 * ((np.clip(d["a"], -1, 1) - d["s"][:-1, :, RES_R]) ** 2).sum(-1) / 100
    np.testing.assert_allclose(extra(d0, w_rate, res=True)[live], want[live], rtol=1e-5, atol=1e-7)
