"""The ball's state now, from frames that arrive late: a Kalman filter.

Per plate axis, state [p mm, v mm/s, b mm/s²]: position and velocity on the
plate and a slowly drifting acceleration bias b (a mis-leveled home, rolling
resistance, anything the input model misses), driven by the acceleration
the host's own command implies,
    a = g_plate,tangential(command)/(1 + k)
(a ball rolling without slip; the plate's own motion is neglected: the
balancer turns the plate about the point where its rotation leaves the ball
alone, control/balancer.py).
Both axes share one covariance: same model, same measurement.

**What the bias may hold.** It takes up a new force in 0.2 s (90 %, by accel and bias_walk), because a ball's resistance turns
with its motion, and a ball that friction holds off its target has to be broken loose. So quick a filter also takes a push of 0.1 s
for a bias (~1900 mm/s² for a push to 300 mm/s), and for a ball held by a hand the whole tilt under it. The balance law leans against the
bias: once the push is over, or the hand gone, the plate throws the ball the other way. A slower bias is no cure: slow enough for
the hand, it leaves unknown balls more than 10 mm off their target 4 times in 10, as quick as this 1 in 10. Size tells the two apart: what
lasts is a lean of the base (1.8° at most on REAL: 200 mm/s²) and the resistance of a ball that rolls (`roll`, up to ~400 mm/s²,
hw/ballsample.py), so |bias| ≤ `bias_max`, their sum. What the frames show beyond it goes to the speed, where a push belongs.
A ball that sticks can need more: its breakaway (`roll_s`) and the lean are up to 860 mm/s². There the law ends at a finite tilt, and the
ball rests farther off its target, 0.073 mm for each mm/s² past the bound (19 mm for the worst ball of the range): a slow offset, not a lost ball.

Frames come `latency` s after their exposure. The filter keeps its history
over the last HISTORY s of host ticks; a frame rewinds to its exposure time,
updates there, and replays the stored inputs back to now. So the estimate
the controller reads is for this instant, not for the frame's.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from operator import itemgetter

import numpy as np

from control import kfkernel
from core.angle import DEG
from core.units import G_MM

HISTORY = 0.15  # s of ticks kept (> the camera latency)
NOISE_GAP = 0.1  # s without a frame: the noise estimate starts again from the next ones
NOISE_CLIP = 4.0  # × r: the most one frame's scatter counts (a Gaussian one is clipped past 2σ, 4.6 % of them; the mean it keeps is 0.92 of σ²)
_TIME = itemgetter(0)


@dataclass(frozen=True)
class KFSpec:
    meas_mm: float = 0.5  # position noise per axis: pixels + the host's pose belief
    accel: float = 30.0  # mm/s^1.5 (√PSD), unmodeled white acceleration: low, so camera noise does not read as velocity
    bias_walk: float = (
        500.0  # mm/s² per √s, how fast the bias may drift: fast, it is the loop's integral action (friction, a
    )
    #   level error and a steady load go there; control/balancer.py)
    bias_still: float = 0.0  # LAB: mm/s² per √s, the walk of a ball at rest (0: bias_walk always)
    wander: float = 0.0  # LAB: mm/s² per √mm: walk² = bias_still² + wander²·|v|, no cap (0: the capped form)
    still_v: float = 60.0  # LAB: mm/s, the speed from which the walk is bias_walk whole (its variance grows with the way rolled)
    bias_max: float = 600.0  # mm/s², the most the bias may hold (the module docstring)
    v0: float = 500.0  # mm/s, initial velocity uncertainty
    b0: float = 300.0  # mm/s², initial bias uncertainty (~2.4° of level error)
    adapt: float = (
        0.02  # per frame: how fast the measurement noise follows what four successive frames show (≥ meas_mm; 0: fixed)
    )
    adapt_scale: float = (
        2.0  # × the σ the frames show that the gain is told: the loop wants more smoothing than the noise alone
    )
    #   (noise 2–4 px: 20 % of the Monte Carlo settles with meas_mm alone, 99 % at 2×, 100 % at 3×; nominal unchanged at 2×)


def ball_accel(pose, k: float) -> np.ndarray:
    """Plate-frame (x, y) acceleration (mm/s²) of a ball rolling on a plate held at `pose`: pose_rotation(…).T @
    (0, 0, −g) in floats as numpy computes it (a C-ordered R's transpose by dgemv: an fma chain; tests/test_kfkernel.py)."""
    r, p, y = pose[3] * DEG, pose[4] * DEG, pose[5] * DEG
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    g0 = math.fma(-sp, -G_MM, math.fma(sy * cp, 0.0, cy * cp * 0.0))
    g1 = math.fma(cp * sr, -G_MM, math.fma(sy * sp * sr + cy * cr, 0.0, (cy * sp * sr - sy * cr) * 0.0))
    return np.array([g0 / (1 + k), g1 / (1 + k)])


class BallKF:
    def __init__(self, k: float, spec: KFSpec = KFSpec()):
        self.k, self.spec = k, spec
        self.x: np.ndarray | None = None  # (2 axes, 3 states)
        self.P = np.zeros((3, 3))
        self.t = 0.0
        self.hist: deque = deque()  # (t, x, P, a over the step that starts at t)
        self.seen = -np.inf  # exposure time of the last frame with the ball
        self._r0 = (
            spec.meas_mm**2 / spec.adapt_scale**2
        )  # mm²: where r rests, so the gain starts at meas_mm's (adapt_scale² · r0)
        self.r = self._r0  # mm², the noise the frames show (spec.adapt); the gain uses _noise_var
        self._z: deque = deque(maxlen=3)  # the last three frames (t, xy)
        self._F, self._g, self._Q = np.eye(3), np.zeros(3), np.zeros((3, 3))  # _fq's, filled in place: only dt changes

    @property
    def recent_frames(self) -> int:
        return len(self._z)

    def fq(self, dt: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Return copies of (F, g, Q) for step `dt` so callers cannot alias the filter's internal buffers."""
        F, g, Q = self._fq(dt)
        return F.copy(), g.copy(), Q.copy()

    def noise_var(self) -> float:
        return self._noise_var()

    def _fq(self, dt: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """F, g and Q of a step dt (the filter's own buffers, valid until the next call): Q = accel² g gᵀ / dt +
        diag(0, 0, bias_walk² dt), entry by entry in the order numpy computed it (a product, its quotient, the sum with
        the diagonal's zero), so the same bits as building the arrays anew."""
        s = self.spec
        F, g, Q = self._F, self._g, self._Q
        h = dt * dt / 2
        F[0, 1], F[0, 2], F[1, 2] = dt, h, dt
        g[0], g[1] = h, dt
        a2 = s.accel**2
        Q[0, 0], Q[0, 1], Q[1, 1] = a2 * (h * h) / dt, a2 * (h * dt) / dt, a2 * (dt * dt) / dt
        Q[1, 0], Q[2, 2] = Q[0, 1], s.bias_walk**2 * dt  # (g's third entry is 0: the rest of Q stays 0)
        return F, g, Q

    def _step(self, x, P, a, dt):
        """x F^T + a g^T, F P F^T + Q (F, g, Q: `_fq`'s) in numba, numpy's bits (control/kfkernel.py)."""
        s = self.spec
        return kfkernel.step(x, P, a, float(dt), s.accel**2, self._walk2(x), np.empty((2, 3)), np.empty((3, 3)))

    def _walk2(self, x) -> float:
        s = self.spec
        if s.bias_still <= 0:
            return s.bias_walk**2
        if s.wander > 0:
            return s.bias_still**2 + s.wander**2 * math.hypot(x[0, 1], x[1, 1])
        part = min(1.0, math.hypot(x[0, 1], x[1, 1]) / s.still_v)
        return s.bias_still**2 + (s.bias_walk**2 - s.bias_still**2) * part

    def predict(self, t: float, a: np.ndarray) -> None:
        """Advance to t with the input acceleration `a` (2,) held since self.t.
        Before the first frame only the inputs are kept (x is None)."""
        if t < self.t - 1e-12:
            raise ValueError(f"predict to {t} s: the filter is already at {self.t} s")
        if t > self.t:
            self.hist.append(
                (self.t, None if self.x is None else self.x.copy(), None if self.x is None else self.P.copy(), a.copy())
            )
            if self.x is not None:
                self.x, self.P = self._step(self.x, self.P, a, t - self.t)
            while self.hist and self.hist[0][0] < t - HISTORY:
                self.hist.popleft()
        self.t = t

    def _noise(self, t: float, xy: np.ndarray) -> None:
        """R from the frames themselves: a frame's miss from the parabola through the three before it is noise alone (a ball
        under a constant acceleration, a table shake's too, lies on one) with variance R·(1 + Σ wᵢ²), wᵢ the parabola's
        weights at t."""
        z = self._z
        if z and t - z[-1][0] > NOISE_GAP:  # frames dropped (a parabola over the gap says nothing of noise)
            z.clear()
        if len(z) == 3 and t > z[2][0] > z[1][0] > z[0][0]:
            w = [np.prod([(t - z[j][0]) / (z[i][0] - z[j][0]) for j in range(3) if j != i]) for i in range(3)]
            miss = xy - sum(wi * zi[1] for wi, zi in zip(w, z, strict=True))
            sample = float(np.mean(miss**2)) / (1 + sum(wi * wi for wi in w))
            # a misdetection must not read as noise: one sample moves r by at most (NOISE_CLIP − 1)·adapt of itself (and the three
            # parabolas after it, which it is in) — a 100 mm outlier raises the gain's R by ~1.3×, not by ×1000
            self.r += self.spec.adapt * (min(sample, NOISE_CLIP * max(self.r, self._r0)) - self.r)
        z.append((t, xy.copy()))

    def _noise_var(self) -> float:
        """mm², the measurement variance of the gain: meas_mm's, or (adapt_scale · what the frames show) where that is more."""
        s = self.spec
        return max(s.meas_mm**2, s.adapt_scale**2 * self.r) if s.adapt > 0 else s.meas_mm**2

    def _bounded(self, x: np.ndarray) -> np.ndarray:
        """x with its bias (both axes together) shortened to `bias_max` where it is longer."""
        b = math.hypot(x[0, 2], x[1, 2])
        if b > self.spec.bias_max:
            x[:, 2] *= self.spec.bias_max / b
        return x

    def correct(self, t_meas: float, xy: np.ndarray, blur: float = 0.0) -> None:
        """A frame exposed at t_meas (<= self.t) saw the ball at xy (mm); `blur` (mm²): this one's noise beyond every frame's. A frame whose position
        is not finite saw nothing: one such number would stay in the state for good (every later correction of a NaN is NaN)."""
        if t_meas > self.t + 1e-12:
            raise ValueError(f"frame at {t_meas} s is ahead of the filter ({self.t} s): predict first")
        if np.isfinite(xy).all():
            self._correct(t_meas, xy, blur)

    def _correct(self, t_meas: float, xy: np.ndarray, blur: float) -> None:
        s = self.spec
        hist = list(self.hist)
        i = bisect_right(hist, t_meas, key=_TIME) - 1  # the last entry at or before t_meas (they are in time order)
        i = i if i >= 0 else None
        if i is None and self.x is not None:  # older than the history: too late to use
            return
        self.seen = max(self.seen, t_meas)
        if s.adapt > 0:
            self._noise(t_meas, xy)
        a = hist[i][3] if i is not None else np.zeros(2)
        if (
            self.x is None or i is None or hist[i][1] is None
        ):  # (no entry, with a state: returned above)  # the first frame: start at its exposure
            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])
            P = np.diag([s.meas_mm**2 + blur, s.v0**2, s.b0**2])
        else:
            t0, x, P, _ = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x, P)
            K = P[:, 0] / (P[0, 0] + self._noise_var() + blur)
            x = self._bounded(x + np.outer(xy - x[:, 0], K))
            P = P - np.outer(K, P[0, :])
        # keep the corrected state as its own entry, then replay to now (control/kfkernel.py replay: `_step` after
        # `_step` into one array; the entries hold its rows)
        later = hist[i + 1 :] if i is not None else hist
        ts, aa = [t_meas, *(h[0] for h in later)], [a, *(h[3] for h in later)]
        m = len(ts)
        X, PP = np.empty((m + 1, 2, 3)), np.empty((m + 1, 3, 3))
        X[0], PP[0] = x, P
        kfkernel.replay(np.array([*ts, self.t]), np.array(aa), s.accel**2, self._walk2(x), X, PP)
        new = hist[: i + 1] if i is not None else []
        new.extend(zip(ts, X[:m], PP[:m], aa, strict=True))
        self.x, self.P, self.hist = X[m], PP[m], deque(new)

    def restart(self) -> None:
        """What was followed was not this ball: forget its state, keep the inputs; the next frame starts anew."""
        self.x = None
        self.hist = deque((t, None, None, a) for t, _, _, a in self.hist)
        self._z.clear()

    def state(self) -> dict:
        """Now: position, velocity (mm, mm/s; (2,)), bias (mm/s², |bias| ≤ bias_max), 1σ position."""
        if self.x is None:
            return {"ok": False}
        return {
            "ok": True,
            "pos": self.x[:, 0].copy(),
            "vel": self.x[:, 1].copy(),
            "bias": self.x[:, 2].copy(),
            "sigma": float(np.sqrt(self.P[0, 0])),
            "seen": self.seen,
            "P": self.P,
        }
