"""A sustained load on the ball (wind, a tilted table), told from the tail of a push by how long it has held.

The filter's bias (balance/estimator.py) learns a load over seconds, and the balancer's integral runs only within
`i_band` of the target (balance/control.py): a constant rolling acceleration d holds the ball at
e = d·K[3]/K[1] out (10.2 mm at 0.476 m/s², the default's wind limit; 28 mm at the full tilt's 1.37), where
neither acts. Learning faster or integrating wider also takes in a push (a hand: 300–800 mm/s² for
0.2–0.8 s, balance/montecarlo.py) and gives it back after it ends (docs/balance-limits.md: seven gates, `bias_walk`).
While a load acts the two cannot be told apart; what tells them apart is that a push ends.

So this tests the frames themselves for a constant load over the last `load_t` s. With C2(t) the double
integral of the acceleration the host's own command gives the ball (the filter's input), y = xy − C2 is
    y(t) = p0 + v0·t + d·t²/2 + noise
exactly while the load d (all the input model misses) is constant, whatever the balancer did meanwhile. A
least-squares quadratic over the window's frames estimates d; the window holds one load when its residual is
noise (mean square ≤ LOAD_CHI·r + load_res², r the filter's own estimate of the frames' noise, balance/estimator.py
`_noise`), a GLR for one change of load at any time inside it (the quadratic plus a hinge (t − τ)₊²/2) finds
none (a change near the window's start: by the residual alone a push of 0.75–0.8 s whose onset sat within ~0.1 s
of the window's start passed, 10 of 1000 Monte Carlo trials), and its newest RECENT s do not lean off the fit
(a change that has just begun). Taken, the load stays while the residual and the newest frames hold: the hinge
test, run on windows that hold the ball's return from a 25 mm wind offset (the input model's errors while the
plate moves fast), dropped it for a frame or two at a time and the dropped wind threw the ball back out. A push ends inside any window longer than it
(MC pushes ≤ 0.8 s; load_t 1 s), a table shake or a kick is no quadratic, a level error
is a load (≤ ~260 mm/s² at ±1.5°, below load_min: the bias's, as before). Once a window holds one load whose
part the bias has not learned, |d − b| ≥ load_min, the load L = d − b is the balancer's (balance/control.py adds
it to the bias it reads), frame by frame while the windows keep holding one load (L shrinks as the bias learns
d), and 0 from the first frame that does not. The tests are those of a change detector on the model's residual
(Basseville & Nikiforov 1993, *Detection of Abrupt Changes*, ch. 2: a GLR of "one regime in the window"),
with a duration prior: a load that has held load_t is taken to stay.

Kernels in numba (`tick` per host tick, `fit` per frame); units mm, s."""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

TICKS = 512  # host ticks kept for C2 at a frame's exposure (0.64 s at 800 Hz: > the filter's HISTORY + a frame's lateness)
FRAMES = 512  # frames kept (4.3 s at 120 fps: > load_t)
LOAD_CHI = 1.5  # × r: a window's mean-square residual still noise (N ≥ 100 frames: its sd is 0.14 r)
RECENT = 0.1  # s: the newest frames, whose mean residual must not lean off the fit (3 σ of their mean)
CHANGE_SIG, CHANGE_MIN, CHANGE_FLOOR = 3.0, 0.2, 100.0  # a change of load inside the window (`_change`): a step whose
#   3 σ lower bound exceeds 20 % of the load + 100 mm/s²
MIN_FRAMES = 30


@numba.njit(cache=True)
def tick(T, n, t, a0, a1):
    """The input (a0, a1) mm/s² held from the last entry's time to t: entry n − 1 gets it, entry n is t's
    (t, C1, C2) -> n + 1 (entries at index % TICKS; T (TICKS, 7): t, c1x, c1y, c2x, c2y, ax, ay)."""
    if n == 0:
        k = 0
        T[k, 0], T[k, 1], T[k, 2], T[k, 3], T[k, 4], T[k, 5], T[k, 6] = t, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        return 1
    p = (n - 1) % TICKS
    dt = t - T[p, 0]
    if dt <= 0.0:
        return n
    T[p, 5], T[p, 6] = a0, a1
    k = n % TICKS
    T[k, 0] = t
    T[k, 3] = T[p, 3] + T[p, 1] * dt + a0 * dt * dt / 2
    T[k, 4] = T[p, 4] + T[p, 2] * dt + a1 * dt * dt / 2
    T[k, 1], T[k, 2] = T[p, 1] + a0 * dt, T[p, 2] + a1 * dt
    T[k, 5], T[k, 6] = 0.0, 0.0
    return n + 1


@numba.njit(cache=True)
def c2_at(T, n, t, out):
    """C2 (2,) at time t into out; False when t is outside the ticks kept."""
    lo = max(0, n - TICKS)
    if n == 0 or t < T[lo % TICKS, 0] or t > T[(n - 1) % TICKS, 0]:
        return False
    i = n - 1
    while i > lo and T[i % TICKS, 0] > t:
        i -= 1
    k = i % TICKS
    tau = t - T[k, 0]
    out[0] = T[k, 3] + T[k, 1] * tau + T[k, 5] * tau * tau / 2
    out[1] = T[k, 4] + T[k, 2] * tau + T[k, 6] * tau * tau / 2
    return True


@numba.njit(cache=True)
def _quad(F, j, m, t1, X):
    """Least squares y = X0 + X1·x + X2·x²/2 (x = t − t1) over frames j … m − 1 into X (3, 2) -> var(X2) per unit
    noise variance ((AᵀA)⁻¹[2, 2])."""
    A = np.zeros((3, 3))
    B = np.zeros((3, 2))
    for i in range(j, m):
        k = i % FRAMES
        x = F[k, 0] - t1
        b0, b1, b2 = 1.0, x, x * x / 2
        A[0, 0] += b0 * b0
        A[0, 1] += b0 * b1
        A[0, 2] += b0 * b2
        A[1, 1] += b1 * b1
        A[1, 2] += b1 * b2
        A[2, 2] += b2 * b2
        for c in range(2):
            B[0, c] += b0 * F[k, 1 + c]
            B[1, c] += b1 * F[k, 1 + c]
            B[2, c] += b2 * F[k, 1 + c]
    A[1, 0], A[2, 0], A[2, 1] = A[0, 1], A[0, 2], A[1, 2]
    X[:, :] = np.linalg.solve(A, B)
    return np.linalg.inv(A)[2, 2]


@numba.njit(cache=True)
def _change(F, j, m, t1, r, d):
    """Whether the window j … m − 1 holds a change of load: for each candidate time τ (every other frame, the newest
    RECENT s left to the lean test) the hinge (x − τ)₊²/2 orthogonal to the quadratic, h⊥; adding it lowers the
    residual by (h⊥·y)²/(h⊥·h⊥) (the GLR of a change at τ, χ²(1) in units of r under one load) with the step
    Δ = (h⊥·y)/(h⊥·h⊥), σ_Δ = √(r/h⊥·h⊥); a change when Δ's CHANGE_SIG σ lower bound exceeds CHANGE_MIN·|d| +
    CHANGE_FLOOR: significant AND large (near the window's start h⊥ is small, Δ ill-determined; the frames' noise
    can be 0.1 mm, where a 3 % model error of the input is already "significant"). r: the larger of the filter's
    frame noise and the window's own residual."""
    N = m - j
    Q = np.empty((N, 3))
    for i in range(N):
        x = F[(j + i) % FRAMES, 0] - t1
        Q[i, 0], Q[i, 1], Q[i, 2] = 1.0, x, x * x / 2
    for c in range(3):  # Gram–Schmidt: Q's columns orthonormal, spanning the quadratic
        for p in range(c):
            dot = 0.0
            for i in range(N):
                dot += Q[i, c] * Q[i, p]
            for i in range(N):
                Q[i, c] -= dot * Q[i, p]
        nn = 0.0
        for i in range(N):
            nn += Q[i, c] * Q[i, c]
        nn = math.sqrt(nn)
        for i in range(N):
            Q[i, c] /= nn
    h = np.empty(N)
    for q in range(2, N, 2):
        tau = F[(j + q) % FRAMES, 0] - t1
        if tau > -RECENT:
            break
        for i in range(N):
            x = F[(j + i) % FRAMES, 0] - t1
            h[i] = (x - tau) * (x - tau) / 2 if x > tau else 0.0
        for c in range(3):
            dot = 0.0
            for i in range(N):
                dot += h[i] * Q[i, c]
            for i in range(N):
                h[i] -= dot * Q[i, c]
        hh = 0.0
        for i in range(N):
            hh += h[i] * h[i]
        if hh <= 0.0:
            continue
        for c in range(2):
            hy = 0.0
            for i in range(N):
                hy += h[i] * F[(j + i) % FRAMES, 1 + c]
            if abs(hy / hh) - CHANGE_SIG * math.sqrt(r / hh) > CHANGE_MIN * d + CHANGE_FLOOR:
                return True
    return False


@numba.njit(cache=True)
def fit(F, m, window, r, res, need, out):
    """Frames F (FRAMES, 3: t, y0, y1), m of them so far (index % FRAMES), the last `window` s: the quadratic's
    out[0:2] = d (mm/s²), out[2] = mean-square residual (mm², per axis), out[3] = 1.0 when the window holds one
    load (filled; residual noise; the newest RECENT s not leaning off the fit; and, to take it, need = (b0, b1, min,
    on) with on 0: |d − bias| ≥ min and no change of load inside the window, `_change`), else 0.0."""
    out[0], out[1], out[2], out[3] = 0.0, 0.0, 0.0, 0.0
    if m < MIN_FRAMES:
        return
    t1 = F[(m - 1) % FRAMES, 0]
    lo = max(0, m - FRAMES)
    j = m - 1
    while j - 1 >= lo and F[(j - 1) % FRAMES, 0] >= t1 - window:
        j -= 1
    N = m - j
    if N < MIN_FRAMES or t1 - F[j % FRAMES, 0] < 0.95 * window:
        return
    X = np.empty((3, 2))
    _quad(F, j, m, t1, X)
    ss, rs0, rs1, nr = 0.0, 0.0, 0.0, 0
    for i in range(j, m):
        k = i % FRAMES
        x = F[k, 0] - t1
        e0 = F[k, 1] - (X[0, 0] + X[1, 0] * x + X[2, 0] * x * x / 2)
        e1 = F[k, 2] - (X[0, 1] + X[1, 1] * x + X[2, 1] * x * x / 2)
        ss += e0 * e0 + e1 * e1
        if x >= -RECENT:
            rs0 += e0
            rs1 += e1
            nr += 1
    ms = ss / (2 * (N - 3))
    out[0], out[1], out[2] = X[2, 0], X[2, 1], ms
    nr = max(nr, 1)
    lean = 3 * math.sqrt(r / nr) + res
    if ms > LOAD_CHI * r + res * res or abs(rs0) / nr > lean or abs(rs1) / nr > lean:
        return
    if need[3] == 0.0:  # taking it: one load over the whole window (taken, it stays while the newest frames hold)
        if math.hypot(X[2, 0] - need[0], X[2, 1] - need[1]) < need[2]:
            return  # one load, but one the bias has (a level error): not taken, no need to look for a change
        if _change(F, j, m, t1, max(r, ms, 1e-12), math.hypot(X[2, 0], X[2, 1])):
            return
    out[3] = 1.0


class Load:
    """The sustained-load test beside a filter (host/modes.py Balance): `tick` with the filter's every input,
    `frame` with every frame it corrects with; `L` (2,) mm/s² the load the balancer adds to the bias."""

    def __init__(self, spec):
        """spec: a KFSpec (load_min mm/s², load_t s, load_res mm)."""
        self.min, self.window, self.res = float(spec.load_min), float(spec.load_t), float(spec.load_res)
        self.T, self.n = np.zeros((TICKS, 7)), 0
        self.F, self.m = np.zeros((FRAMES, 3)), 0
        self.on, self.L, self.d = False, np.zeros(2), np.zeros(2)
        self._c2, self._out, self._need = np.zeros(2), np.zeros(4), np.zeros(4)

    def tick(self, t: float, a: np.ndarray) -> None:
        self.n = tick(self.T, self.n, float(t), float(a[0]), float(a[1]))

    def frame(self, t: float, xy: np.ndarray, bias: np.ndarray, r: float) -> None:
        """A frame exposed at t saw the ball at xy (plate mm); bias (2,) the filter's now, r its noise (mm²)."""
        if self.m and t <= self.F[(self.m - 1) % FRAMES, 0] or not c2_at(self.T, self.n, float(t), self._c2):
            return
        k = self.m % FRAMES
        self.F[k, 0], self.F[k, 1], self.F[k, 2] = t, xy[0] - self._c2[0], xy[1] - self._c2[1]
        self.m += 1
        self._need[:] = bias[0], bias[1], self.min, float(self.on)
        fit(self.F, self.m, self.window, float(r), self.res, self._need, self._out)
        self.d[:] = self._out[0:2]
        if self._out[3] > 0:  # one load, needed (fit's `need`)
            self.on, self.L = True, self.d - bias
        else:
            self.on, self.L = False, np.zeros(2)
