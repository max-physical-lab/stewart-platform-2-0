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

**What of the bias is the ball's own.** Its resistance to rolling turns with its motion, and what it answers the tilt more or less than the model says
turns with the tilt. In b both are always late: a tennis ball going round a path stays 6–8 mm off it for its resistance alone (docs/balance-limits.md).
So the filter fits the two and the plate's level to what it saw of the rolling ball (control/ballfit.py; `state`'s `fit`), at all times and with nothing
known of a ball beforehand. The bias answers a change `_lag` later, and is held against the motion and the tilt of that long ago; one at `bias_max` is cut
short, and tells nothing (a hand rolls the ball, a push). On a circle a plate later than the input model reads as less resistance, and what is learnt
there stands for both.

Along a path (`predict`'s `led`) b is turned with the motion and the tilt as the fit says, so only what the fit does not know is late; `state`'s `led` tells
the law b without these two parts, which the law reckons for the way ahead. b goes on where it was when a path begins or is left, and when the fit changes.
What the law leans against, the resistance and the rest of b, stays within `bias_max` as b does without them: where the two are more, the rest gives way.
Off a path b is the bias alone: a move to a point or a push is over in a second, too short to gain by it.

Frames come `latency` s after their exposure. The filter keeps its history
over the last KEPT s of host ticks; a frame rewinds to its exposure time,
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
from control.ballfit import BallFit, Fit
from core.angle import DEG
from core.units import G_MM

HISTORY = 0.15  # s: a frame older than this comes too late to be used (> the camera latency)
KEPT = 0.3  # s of ticks kept: for such a frame, and for what the bias answers to (`_lag`)
NOISE_GAP = 0.1  # s without a frame: the noise estimate starts again from the next ones
NOISE_CLIP = 4.0  # × r: the most one frame's scatter counts (a Gaussian one is clipped past 2σ, 4.6 % of them; the mean it keeps is 0.92 of σ²)
ROLLS = 60.0  # mm/s: a ball this fast rolls for certain, and its resistance counts in full; at half of it and less it counts for nothing
FRAME_S, FRAME_AGE = 1 / 120, 0.03  # s from a frame to the next, and until the filter has it (hw/camera.py)
SETTLES = 0.15  # s of free rolling before the bias tells of it alone
FULL = 0.95  # of bias_max: a bias this long is cut short, and tells only that more is missing
_TIME = itemgetter(0)


@dataclass(frozen=True)
class KFSpec:
    meas_mm: float = 0.5  # position noise per axis: pixels + the host's pose belief
    accel: float = 30.0  # mm/s^1.5 (√PSD), unmodeled white acceleration: low, so camera noise does not read as velocity
    bias_walk: float = (
        500.0  # mm/s² per √s, how fast the bias may drift: fast, it is the loop's integral action (friction, a
    )
    #   level error and a steady load go there; control/balancer.py)
    bias_max: float = 600.0  # mm/s², the most the bias may hold (the module docstring)
    roll_max: float = 400.0  # mm/s², the most resistance that is learnt (the worst ball's, hw/ballsample.py; 0: none)
    answer_max: float = 0.35  # the most a ball is learnt to answer the tilt more or less than the model says (0: none)
    free_mm: float = 112.0  # mm: a ball farther from the plate's centre may touch its rail (host/base/tracking.py RAIL_MM), and teaches nothing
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


def resistance(v, roll: float) -> np.ndarray:
    """(2,) mm/s²: what a resistance to rolling of `roll` mm/s² does to a ball at the velocity v (mm/s)."""
    s = math.hypot(v[0], v[1])
    if s <= ROLLS / 2:
        return np.zeros(2)
    return np.asarray(v, float) * (-roll * min(1.0, 2 * s / ROLLS - 1) / s)


def _own(fit: Fit, v, a) -> np.ndarray:
    """(2,) mm/s²: what the ball's own two numbers add to the input a at the velocity v."""
    return resistance(v, fit.roll) + (fit.answer - 1) * a


class BallKF:
    def __init__(self, k: float, spec: KFSpec = KFSpec()):
        self.k, self.spec = k, spec
        self.x: np.ndarray | None = None  # (2 axes, 3 states)
        self.P = np.zeros((3, 3))
        self.t = 0.0
        self.hist: deque = deque()  # (t, x, P, a over the step that starts at t, d: what x's bias was turned by at t)
        self.led: tuple | None = None  # along a path: the (velocity, input) that the bias was turned to last
        self.fit, self.free = BallFit(spec.roll_max, spec.answer_max), 0.0  # s the ball has been rolling freely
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
        return kfkernel.step(x, P, a, float(dt), s.accel**2, s.bias_walk**2, np.empty((2, 3)), np.empty((3, 3)))

    def predict(self, t: float, a: np.ndarray, led: bool = False) -> None:
        """Advance to t with the input acceleration `a` (2,) held since self.t; `led`: the ball is led along a path.
        Before the first frame only the inputs are kept (x is None)."""
        if t < self.t - 1e-12:
            raise ValueError(f"predict to {t} s: the filter is already at {self.t} s")
        if t > self.t:
            d = np.zeros(2)
            if self.x is not None:
                self._learn(t - self.t)
                now = (self.x[:, 1].copy(), a.copy()) if led else None
                if now is not None and self.led is not None:
                    d = _own(self.fit.now, *now) - _own(self.fit.now, *self.led)
                    self.x[:, 2] += d
                self.led = now
            x, P = (None, None) if self.x is None else (self.x.copy(), self.P.copy())
            self.hist.append((self.t, x, P, a.copy(), d))
            if self.x is not None:
                self.x, self.P = self._step(self.x, self.P, a, t - self.t)
            while self.hist and self.hist[0][0] < t - KEPT:
                self.hist.popleft()
        self.t = t

    def _lag(self) -> float:
        """s from a change of what the tilt does not explain to the bias' answer: a frame's age, and 2/w, w the radius of the filter's three poles (a
        Butterworth filter's: the noisier the frames, the slower)."""
        return min(FRAME_AGE + 2 * (self._noise_var() * FRAME_S / self.spec.bias_walk**2) ** (1 / 6), KEPT)

    def _learn(self, dt: float) -> None:
        """dt s more of what the bias says of the ball, held against how it rolled `_lag` ago; nothing while no frame tells it, or while more is missing than
        the bias holds (a hand moves the ball, or a push)."""
        i = bisect_right(self.hist, self.t - self._lag(), key=_TIME) - 1
        then = self.hist[i] if i >= 0 else None
        full = math.hypot(*self._rest(self.x, self.led[1] if self.led is not None else np.zeros(2))) > FULL * self.spec.bias_max
        if full or then is None or then[1] is None or not self._rolls(then[1]) or not self._rolls(self.x):
            self.free = 0.0
            return
        self.free += dt
        if self.free < SETTLES or self.t - self.seen > NOISE_GAP:
            return
        v, a, b = then[1][:, 1], then[3], self.x[:, 2]
        if self.led is not None:  # (b was turned at once with what the fit knows)
            b = b - _own(self.fit.now, *self.led) + _own(self.fit.now, v, a)
        self.fit.add(dt, -v / math.hypot(v[0], v[1]), a, b)

    def _rolls(self, x: np.ndarray) -> bool:
        return math.hypot(x[0, 1], x[1, 1]) >= ROLLS and math.hypot(x[0, 0], x[1, 0]) <= self.spec.free_mm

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

    def _rest(self, x: np.ndarray, a: np.ndarray) -> np.ndarray:
        """(2,) mm/s²: the bias of x, along a path without what the ball is known to answer the tilt a more or less."""
        return x[:, 2] - (self.fit.now.answer - 1) * a if self.led is not None else x[:, 2]

    def _bounded(self, x: np.ndarray, a: np.ndarray) -> np.ndarray:
        """x with the `_rest` of its bias (both axes together) shortened to `bias_max` where it is longer."""
        rest = self._rest(x, a)
        b = math.hypot(rest[0], rest[1])
        if b > self.spec.bias_max:
            x[:, 2] = x[:, 2] - rest + rest * (self.spec.bias_max / b)
        return x

    def correct(self, t_meas: float, xy: np.ndarray) -> None:
        """A frame exposed at t_meas (<= self.t) saw the ball at xy (mm). A frame whose position is not finite saw nothing: one such
        number would stay in the state for good (every later correction of a NaN is NaN)."""
        if t_meas > self.t + 1e-12:
            raise ValueError(f"frame at {t_meas} s is ahead of the filter ({self.t} s): predict first")
        if np.isfinite(xy).all():
            self._correct(t_meas, xy)

    def _correct(self, t_meas: float, xy: np.ndarray) -> None:
        s = self.spec
        hist = list(self.hist)
        i = bisect_right(hist, t_meas, key=_TIME) - 1  # the last entry at or before t_meas (they are in time order)
        i = i if i >= 0 else None
        if self.x is not None and (i is None or t_meas < self.t - HISTORY):
            return
        self.seen = max(self.seen, t_meas)
        if s.adapt > 0:
            self._noise(t_meas, xy)
        a = hist[i][3] if i is not None else np.zeros(2)
        if (
            self.x is None or i is None or hist[i][1] is None
        ):  # (no entry, with a state: returned above)  # the first frame: start at its exposure
            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])
            P = np.diag([s.meas_mm**2, s.v0**2, s.b0**2])
        else:
            t0, x, P, _, _ = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x, P)
            K = P[:, 0] / (P[0, 0] + self._noise_var())
            x = self._bounded(x + np.outer(xy - x[:, 0], K), a)
            P = P - np.outer(K, P[0, :])
        # keep the corrected state as its own entry, then replay to now (control/kfkernel.py replay: `_step` after
        # `_step` into one array; the entries hold its rows)
        later = hist[i + 1 :] if i is not None else hist
        ts, aa, dd = [t_meas, *(h[0] for h in later)], [a, *(h[3] for h in later)], [np.zeros(2), *(h[4] for h in later)]
        m = len(ts)
        X, PP = np.empty((m + 1, 2, 3)), np.empty((m + 1, 3, 3))
        X[0], PP[0] = x, P
        turned = np.cumsum(dd, axis=0)  # (a bias turned by d is one that stays, and an input more by d from then on)
        kfkernel.replay(np.array([*ts, self.t]), np.array(aa) + turned, s.accel**2, s.bias_walk**2, X, PP)
        X[:m, :, 2] += turned
        X[m, :, 2] += turned[-1]
        new = hist[: i + 1] if i is not None else []
        new.extend(zip(ts, X[:m], PP[:m], aa, dd, strict=True))
        self.x, self.P, self.hist = X[m], PP[m], deque(new)

    def restart(self) -> None:
        """What was followed was not this ball: forget its state, keep the inputs; the next frame starts anew."""
        self.x = None
        self.hist = deque((t, None, None, a, np.zeros(2)) for t, _, _, a, _ in self.hist)
        self._z.clear()
        self.led, self.free = None, 0.0
        self.fit.forget()

    def state(self) -> dict:
        """Now: position, velocity (mm, mm/s; (2,)), bias (mm/s²; off a path |bias| ≤ bias_max), 1σ position; `fit` (control/ballfit.py Fit); `led`, along
        a path: (the bias without what is the ball's own, its resistance, its answer to the tilt; |the first| + the second ≤ bias_max), else None."""
        if self.x is None:
            return {"ok": False}
        fit, led = self.fit.now, None
        if self.led is not None:
            rest, most = self.x[:, 2] - _own(fit, *self.led), self.spec.bias_max - fit.roll
            led = rest * min(1.0, most / max(math.hypot(rest[0], rest[1]), 1e-9)), fit.roll, fit.answer
        return {
            "ok": True,
            "pos": self.x[:, 0].copy(),
            "vel": self.x[:, 1].copy(),
            "bias": self.x[:, 2].copy(),
            "sigma": float(np.sqrt(self.P[0, 0])),
            "seen": self.seen,
            "fit": fit,
            "led": led,
        }
