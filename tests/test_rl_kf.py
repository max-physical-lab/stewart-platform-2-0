"""rl/kf.py: the batched host filter follows BallKF fed the same calls."""

import numpy as np

from balance.estimator import BallKF, KFSpec
from rl.kf import Batch, correct, predict


def _drive(spec: KFSpec, seed: int, latency: float, ticks: int = 2400, n: int = 3):
    rng = np.random.default_rng(seed)
    ref = [BallKF(0.4, spec) for _ in range(n)]
    b = Batch.new(n, spec)
    tick, fps = 1 / 800, 120.0
    phase = rng.uniform(0, 1 / fps, n)
    pending = [[] for _ in range(n)]
    worst = 0.0
    for k in range(1, ticks + 1):
        t = k * tick
        for i in range(n):
            while phase[i] <= t - latency:  # exposures whose frame has arrived
                pending[i].append((phase[i], rng.normal(0, 3, 2) + 40 * np.sin(phase[i])))
                phase[i] += 1 / fps
            for tm, xy in pending[i]:
                ref[i].correct(tm, xy)
                correct(i, tm, xy[0], xy[1], *b.args())
            pending[i].clear()
            a = rng.normal(0, 800, 2)
            ref[i].predict(t, a)
            predict(i, t, a[0], a[1], *b.args())
            if ref[i].x is not None:
                assert b.ok[i]
                worst = max(worst, float(np.abs(ref[i].x - b.x[i]).max()), float(np.abs(ref[i].P - b.P[i]).max()) * 1e-3)
                assert abs(ref[i].r - b.r[i]) <= 1e-12 * max(1.0, ref[i].r)
    return worst


def test_batch_follows_ballkf():
    for spec, lat in ((KFSpec(), 0.020), (KFSpec(adapt=0.0), 0.037), (KFSpec(), 0.0103)):
        assert _drive(spec, 1, lat) <= 1e-9


def test_reset_starts_over():
    b = Batch.new(2)
    predict(0, 0.01, 0.0, 0.0, *b.args())
    correct(0, 0.005, 1.0, 2.0, *b.args())
    assert b.ok[0] and not b.ok[1]
    b.reset(0, 0.5)
    assert not b.ok[0] and b.hn[0] == 0 and b.t[0] == 0.5
