"""balance/estimator.py BallKF over a batch of envs, in numba: the host's own ball filter as the policy's observation.

Same operations in the same order as BallKF (predict, correct with rewind
to the exposure and replay to now, the frames' own noise estimate), with
kfkernel.step for every propagation, so a batch row follows a BallKF fed the
same calls to the last bits of the noise estimate (tests/test_rl_kf.py).
Per env the history is a window of a fixed array: entries [s, s + n) in
time order, dropped at the front as BallKF's deque pops left, inserted in
the middle where a frame lands (BallKF rebuilds the deque); compacted when
the window reaches the end.

State per env: x (2 axes, 3: p, v, b), P (3, 3), t, ok (x is not None),
seen; arrays of a `Batch` (one allocation for all envs).
"""

from __future__ import annotations

from dataclasses import dataclass

import numba
import numpy as np

from balance.estimator import HISTORY, NOISE_CLIP, NOISE_GAP, KFSpec
from balance.kfkernel import step
from source.jitcache import fresh

fresh(__file__)

CAP = 512  # history entries per env (BallKF holds ≤ HISTORY·rate + frames in the window ≈ 140 at 800 Hz)


@dataclass
class Batch:
    x: np.ndarray
    P: np.ndarray
    t: np.ndarray
    ok: np.ndarray
    seen: np.ndarray
    r: np.ndarray
    zt: np.ndarray  # the last three frames' (t, xy) for the noise estimate; zn how many
    zx: np.ndarray
    zn: np.ndarray
    ht: np.ndarray  # history: t, x, P, a, has-x; window [hs, hs + hn)
    hx: np.ndarray
    hP: np.ndarray
    ha: np.ndarray
    hk: np.ndarray
    hs: np.ndarray
    hn: np.ndarray
    spec: np.ndarray  # meas², a², bw², v0², b0², adapt, adapt_scale², r0

    @classmethod
    def new(cls, n: int, spec: KFSpec = KFSpec()) -> Batch:
        r0 = spec.meas_mm ** 2 / spec.adapt_scale ** 2
        sp = np.array([spec.meas_mm ** 2, spec.accel ** 2, spec.bias_walk ** 2, spec.v0 ** 2, spec.b0 ** 2, spec.adapt,
                       spec.adapt_scale ** 2, r0])
        b = cls(np.zeros((n, 2, 3)), np.zeros((n, 3, 3)), np.zeros(n), np.zeros(n, np.bool_), np.full(n, -np.inf),
                np.full(n, r0), np.zeros((n, 3)), np.zeros((n, 3, 2)), np.zeros(n, np.int64),
                np.zeros((n, CAP)), np.zeros((n, CAP, 2, 3)), np.zeros((n, CAP, 3, 3)), np.zeros((n, CAP, 2)),
                np.zeros((n, CAP), np.bool_), np.zeros(n, np.int64), np.zeros(n, np.int64), sp)
        return b

    def args(self) -> tuple:
        return (self.x, self.P, self.t, self.ok, self.seen, self.r, self.zt, self.zx, self.zn,
                self.ht, self.hx, self.hP, self.ha, self.hk, self.hs, self.hn, self.spec)

    def reset(self, i, t: float = 0.0) -> None:
        """Env(s) i: a new filter (BallKF(k, spec)) at time t."""
        self.ok[i], self.t[i], self.seen[i], self.r[i], self.zn[i], self.hs[i], self.hn[i] = False, t, -np.inf, self.spec[7], 0, 0, 0


@numba.njit(cache=True)
def _compact(i, ht, hx, hP, ha, hk, hs, hn):
    s, n = hs[i], hn[i]
    for j in range(n):
        ht[i, j], hx[i, j], hP[i, j], ha[i, j], hk[i, j] = ht[i, s + j], hx[i, s + j], hP[i, s + j], ha[i, s + j], hk[i, s + j]
    hs[i] = 0


@numba.njit(cache=True)
def predict(i, t, a0, a1, x, P, tt, ok, seen, r, zt, zx, zn, ht, hx, hP, ha, hk, hs, hn, spec):
    """BallKF.predict(t, (a0, a1)) on env i."""
    if t > tt[i]:
        if hs[i] + hn[i] >= ht.shape[1]:
            _compact(i, ht, hx, hP, ha, hk, hs, hn)
        e = hs[i] + hn[i]
        ht[i, e], ha[i, e, 0], ha[i, e, 1], hk[i, e] = tt[i], a0, a1, ok[i]
        if ok[i]:
            hx[i, e], hP[i, e] = x[i], P[i]
        hn[i] += 1
        if ok[i]:
            step(hx[i, e], hP[i, e], ha[i, e], t - tt[i], spec[1], spec[2], x[i], P[i])
        while hn[i] > 0 and ht[i, hs[i]] < t - HISTORY:
            hs[i] += 1
            hn[i] -= 1
    tt[i] = t


@numba.njit(cache=True)
def _noise(i, t, z0, z1, r, zt, zx, zn, spec):
    """BallKF._noise."""
    n = zn[i]
    if n > 0 and t - zt[i, n - 1] > NOISE_GAP:
        n = 0
    if n == 3 and t > zt[i, 2] and zt[i, 2] > zt[i, 1] and zt[i, 1] > zt[i, 0]:
        w0 = 1.0
        w1 = 1.0
        w2 = 1.0
        for j in range(3):
            if j != 0:
                w0 *= (t - zt[i, j]) / (zt[i, 0] - zt[i, j])
            if j != 1:
                w1 *= (t - zt[i, j]) / (zt[i, 1] - zt[i, j])
            if j != 2:
                w2 *= (t - zt[i, j]) / (zt[i, 2] - zt[i, j])
        m0 = z0 - (w0 * zx[i, 0, 0] + w1 * zx[i, 1, 0] + w2 * zx[i, 2, 0])
        m1 = z1 - (w0 * zx[i, 0, 1] + w1 * zx[i, 1, 1] + w2 * zx[i, 2, 1])
        sample = (m0 * m0 + m1 * m1) / 2.0 / (1.0 + (w0 * w0 + w1 * w1 + w2 * w2))
        r[i] += spec[5] * (min(sample, NOISE_CLIP * max(r[i], spec[7])) - r[i])
    if n == 3:  # deque(maxlen=3): the oldest goes
        for j in range(2):
            zt[i, j], zx[i, j, 0], zx[i, j, 1] = zt[i, j + 1], zx[i, j + 1, 0], zx[i, j + 1, 1]
        n = 2
    zt[i, n], zx[i, n, 0], zx[i, n, 1] = t, z0, z1
    zn[i] = n + 1


@numba.njit(cache=True)
def correct(i, tm, z0, z1, x, P, tt, ok, seen, r, zt, zx, zn, ht, hx, hP, ha, hk, hs, hn, spec):
    """BallKF.correct(tm, (z0, z1)) on env i."""
    s, n = hs[i], hn[i]
    k = -1  # the last entry at or before tm
    for j in range(n):
        if ht[i, s + j] <= tm:
            k = j
        else:
            break
    if k < 0 and ok[i]:
        return
    seen[i] = max(seen[i], tm)
    if spec[5] > 0:
        _noise(i, tm, z0, z1, r, zt, zx, zn, spec)
    a0 = ha[i, s + k, 0] if k >= 0 else 0.0
    a1 = ha[i, s + k, 1] if k >= 0 else 0.0
    xs, Ps = np.empty((2, 3)), np.empty((3, 3))
    if (not ok[i]) or k < 0 or not hk[i, s + k]:
        xs[:] = 0.0
        xs[0, 0], xs[1, 0] = z0, z1
        Ps[:] = 0.0
        Ps[0, 0], Ps[1, 1], Ps[2, 2] = spec[0], spec[3], spec[4]
    else:
        t0 = ht[i, s + k]
        if tm > t0:
            step(hx[i, s + k], hP[i, s + k], ha[i, s + k], tm - t0, spec[1], spec[2], xs, Ps)
        else:
            xs[:], Ps[:] = hx[i, s + k], hP[i, s + k]
        var = max(spec[0], spec[6] * r[i]) if spec[5] > 0 else spec[0]
        K0, K1, K2 = Ps[0, 0] / (Ps[0, 0] + var), Ps[1, 0] / (Ps[0, 0] + var), Ps[2, 0] / (Ps[0, 0] + var)
        for ax in range(2):
            d = (z0 if ax == 0 else z1) - xs[ax, 0]
            xs[ax, 0], xs[ax, 1], xs[ax, 2] = xs[ax, 0] + d * K0, xs[ax, 1] + d * K1, xs[ax, 2] + d * K2
        p0 = Ps[0].copy()
        Kv = (K0, K1, K2)
        for rr in range(3):
            for c in range(3):
                Ps[rr, c] = Ps[rr, c] - Kv[rr] * p0[c]
    # insert the corrected entry after k, then replay the later entries (and now) from it
    if hs[i] + hn[i] >= ht.shape[1]:
        _compact(i, ht, hx, hP, ha, hk, hs, hn)
        s = hs[i]
    at = s + k + 1
    for j in range(s + hn[i], at, -1):
        ht[i, j], hx[i, j], hP[i, j], ha[i, j], hk[i, j] = ht[i, j - 1], hx[i, j - 1], hP[i, j - 1], ha[i, j - 1], hk[i, j - 1]
    hn[i] += 1
    ht[i, at], hx[i, at], hP[i, at], ha[i, at, 0], ha[i, at, 1], hk[i, at] = tm, xs, Ps, a0, a1, True
    end = s + hn[i]
    for j in range(at, end):
        t_next = ht[i, j + 1] if j + 1 < end else tt[i]
        if j + 1 < end:
            if t_next > ht[i, j]:
                step(hx[i, j], hP[i, j], ha[i, j], t_next - ht[i, j], spec[1], spec[2], hx[i, j + 1], hP[i, j + 1])
            else:
                hx[i, j + 1], hP[i, j + 1] = hx[i, j], hP[i, j]
            hk[i, j + 1] = True
        else:
            if t_next > ht[i, j]:
                step(hx[i, j], hP[i, j], ha[i, j], t_next - ht[i, j], spec[1], spec[2], x[i], P[i])
            else:
                x[i], P[i] = hx[i, j], hP[i, j]
    ok[i] = True
