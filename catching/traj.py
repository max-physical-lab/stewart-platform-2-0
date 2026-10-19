"""Plate heave trajectories for a catch: quintic segments (C², jerk-bounded).

Every segment matches position, velocity and acceleration at both ends, so
a contact that starts at matched velocity *and* acceleration (the plate
falling with the ball at −g, then easing off) starts with zero force: the
"egg catch". Units: mm, s (the host's). Closed-form coefficients: the same
solve batches over N envs (an (N, 6) coefficient array) for the RL path.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
from operator import attrgetter

import numpy as np

from . import nbpath

G_MM = 9810.0


def quintic(t0: float, t1: float, a: tuple, b: tuple) -> np.ndarray:
    """Coefficients c0..c5 in τ = t − t0 of the quintic from a = (z, v, acc)
    at t0 to b at t1 (closed form)."""
    T = t1 - t0
    if T <= 0:
        raise ValueError(f"quintic over {T} s")
    z0, v0, a0 = a
    z1, v1, a1 = b
    h = z1 - z0 - v0 * T - a0 * T * T / 2
    dv = v1 - v0 - a0 * T
    da = a1 - a0
    c3 = (20 * h - 8 * dv * T + da * T * T) / (2 * T ** 3)
    c4 = (-30 * h + 14 * dv * T - 2 * da * T * T) / (2 * T ** 4)
    c5 = (12 * h - 6 * dv * T + da * T * T) / (2 * T ** 5)
    return np.array([z0, v0, a0 / 2, c3, c4, c5])


@dataclass(frozen=True)
class Seg:
    """Never changed (Path copies and path_until share them): frozen, its coefficients read-only."""
    t0: float
    t1: float
    c: np.ndarray

    def __post_init__(self):
        self.c.flags.writeable = False

    def at(self, t: float, d: int = 0) -> float:
        tau = t - self.t0
        c = self.c
        if d == 0:
            return c[0] + tau * (c[1] + tau * (c[2] + tau * (c[3] + tau * (c[4] + tau * c[5]))))
        if d == 1:
            return c[1] + tau * (2 * c[2] + tau * (3 * c[3] + tau * (4 * c[4] + tau * 5 * c[5])))
        return 2 * c[2] + tau * (6 * c[3] + tau * (12 * c[4] + tau * 20 * c[5]))


_T1 = attrgetter("t1")
_NONE, _NO_C = np.empty(0), np.empty((0, 6))


class Path:
    """Piecewise quintic z(t): the first state before the first segment;
    after the last, constant velocity from the last state (acc reads 0:
    every path the planners build ends at rest or cruising)."""

    def __init__(self, z0: float, t0: float = 0.0):
        self.segs: list[Seg] = []
        self.state = (z0, 0.0, 0.0)
        self.t = t0

    def __deepcopy__(self, memo) -> "Path":
        """A new segment list over the same Seg objects (nothing mutates one: `to` appends, path_until builds
        new ones); the planners copy a path per candidate start, and the 2–65 segment copies were 6–9 % of a replan."""
        out = Path.__new__(Path)
        out.segs, out.state, out.t = list(self.segs), self.state, self.t
        return out

    def to(self, t1: float, b: tuple) -> "Path":
        self.segs.append(Seg(self.t, t1, quintic(self.t, t1, self.state, b)))
        self.state, self.t = tuple(map(float, b)), t1
        return self

    def cruise(self, t1: float) -> "Path":
        """Constant velocity (acc 0) until t1."""
        z, v, _ = self.state
        return self.to(t1, (z + v * (t1 - self.t), v, 0.0))

    def at(self, t: float, d: int = 0) -> float:
        if not self.segs or t <= self.segs[0].t0:
            first = self.segs[0] if self.segs else None
            return (first.at(first.t0, d) if first else self.state[0] if d == 0 else 0.0)
        i = bisect_left(self.segs, t, key=_T1)  # the first segment ending at or after t (t1 strictly increasing)
        if i < len(self.segs):
            return self.segs[i].at(t, d)
        z, v, a = self.state
        return z + v * (t - self.t) if d == 0 else v if d == 1 else 0.0

    def span(self, t0: float, dt: float = 1e-3) -> tuple[np.ndarray, np.ndarray]:
        """(t, (3, T) z, v, acc) from t0 to the path's end (catching/nbpath.py)."""
        t = np.arange(t0, self.t + dt / 2, dt)
        return t, nbpath.span(t, *self.packed(t0), *self.tail())

    def packed(self, t0: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """(t0s, t1s, (n, 6) coefficients) of the segments ending at or after t0 (the others cover none of it)."""
        segs = self.segs[bisect_left(self.segs, t0, key=_T1):]
        if not segs:
            return _NONE, _NONE, _NO_C
        return (np.array([s.t0 for s in segs]), np.array([s.t1 for s in segs]), np.array([s.c for s in segs]))

    def tail(self) -> tuple[float, float, float]:
        """After the last segment: cruising from (z, v) at t."""
        return float(self.state[0]), float(self.state[1]), float(self.t)

    def sample(self, dt: float = 1e-4) -> tuple[np.ndarray, np.ndarray]:
        """(t, (3, T) z, v, acc) from the first segment to the last."""
        return self.span(self.segs[0].t0, dt)


def ease_time(v, a: float):
    """Duration of the quintic from a dock (falling at v, acc −g) to rest
    (it travels |v|·T/2) with peak deceleration ≤ a: measured 0.63·a at
    300 mm/s, 0.77·a at 700 (a = 2g)."""
    return 1.875 * np.abs(v) / a + 0.02


def ramp_time(du: float, a_max: float) -> float:
    """Duration of a quintic velocity change du over du·T/2 (acc 0 at both
    ends: the smoothstep velocity profile, peak acc 1.5·du/T)."""
    return 1.5 * abs(du) / a_max


def quintics(T: np.ndarray, a: tuple, b: tuple) -> np.ndarray:
    """quintic() over arrays: T (K,), a and b tuples of (K,) or scalars -> (K, 6)."""
    T = np.asarray(T, float)
    z0, v0, a0 = (np.broadcast_to(np.asarray(x, float), T.shape) for x in a)
    z1, v1, a1 = (np.broadcast_to(np.asarray(x, float), T.shape) for x in b)
    h = z1 - z0 - v0 * T - a0 * T * T / 2
    dv = v1 - v0 - a0 * T
    da = a1 - a0
    return np.stack([z0, v0, a0 / 2, (20 * h - 8 * dv * T + da * T * T) / (2 * T ** 3),
                     (-30 * h + 14 * dv * T - 2 * da * T * T) / (2 * T ** 4),
                     (12 * h - 6 * dv * T + da * T * T) / (2 * T ** 5)], axis=-1)


def poly(c: np.ndarray, tau: np.ndarray, d: int = 0) -> np.ndarray:
    """Evaluate (K, 6) coefficients at tau (K, S) (derivative d)."""
    k = np.arange(6)
    f = np.ones(6) if d == 0 else k.astype(float) if d == 1 else (k * (k - 1)).astype(float)
    pw = np.maximum(k - d, 0)
    return np.einsum("kc,ksc->ks", c * f, tau[..., None] ** pw)


def meet(t_s: float, start: tuple, t: np.ndarray, zb: np.ndarray, vb: np.ndarray, vcap, a_max: float,
         end_frac: float | None = None, lead: float = 0.0, v_dock: float = np.inf, z_lim: tuple = (-np.inf, np.inf),
         ease: float | None = None, t_min: float = 0.02, t_max: float = 0.3, samples: int = 40) -> dict | None:
    """A quintic from `start` (z, v, a) at t_s to the ball in free flight
    (bottom zb, velocity vb on times t, falling), staying below it and within
    z_lim = (z_min, z_max), |v| ≤ vcap(z), |a| ≤ a_max. One batched solve over candidate
    contact times (every ms; no loop).
    - dock (end_frac None, no lead): reach the ball's height, velocity and acceleration
      (−g) at the contact: no impact. Of the feasible contacts where the
      ball falls at ≤ v_dock, the lowest peak acceleration; with none that
      slow, the one where the ball is slowest. With `ease` (mm/s²), the
      way to rest after the dock (ease_time) must stay above z_min too;
    - touch (end_frac): reach end_frac of the speed cap at the contact
      (down, acc 0) `lead` s before it, cruising into it (the cruise too
      within z_min and the cap, the ball above the plate and faster than
      it at the contact): the earliest feasible contact.
    Segments last t_min..t_max s (a long quintic from a moving start swings far).
    Returns {t (contact), t_end (segment end), z, v, a (end state), ...} or None."""
    dock = end_frac is None
    if dock and lead:
        raise ValueError("a dock has no lead cruise")
    z_min, z_max = z_lim
    k = np.flatnonzero((t >= t_s + t_min + lead) & (t <= t_s + t_max + lead) & (vb <= 0))
    k = k[np.unique(np.round(t[k] * 1e3), return_index=True)[1]]
    if not k.size:
        return None
    v1 = vb[k] if dock else -end_frac * vcap(zb[k])
    a1 = np.full(k.size, -G_MM if dock else 0.0)
    z1 = zb[k] - v1 * lead
    T = t[k] - lead - t_s
    c = quintics(T, start, (z1, v1, a1))
    tau = T[:, None] * np.linspace(0, 1, samples)[None, :]
    z, v, acc = poly(c, tau, 0), poly(c, tau, 1), poly(c, tau, 2)
    below = (np.interp(t_s + tau, t, zb) - z >= -1e-6).all(1)
    ok = (below & (np.abs(v) <= vcap(z)).all(1) & (np.abs(acc).max(1) <= a_max) & (z.min(1) >= z_min)
          & (z.max(1) <= z_max) & (z1 >= z_min) & (z1 <= z_max) & (np.abs(v1) <= vcap(z1)))
    if dock and ease is not None:
        ok &= z1 - np.abs(v1) * ease_time(v1, ease) / 2 >= z_min
    if not dock:  # the cruise into the contact
        s2 = np.linspace(0, 1, 9)[None, :] * lead
        zc = z1[:, None] + v1[:, None] * s2
        ok &= ((zb[k] >= z_min) & (np.abs(v1) <= vcap(zb[k])) & (vb[k] < v1)
               & (np.interp(t[k][:, None] - lead + s2, t, zb) - zc >= -1e-6).all(1))
    if not ok.any():
        return None
    peak = np.abs(acc).max(1)
    if dock:
        slow = ok & (-vb[k] <= v_dock)
        i = np.flatnonzero(slow)[np.argmin(peak[slow])] if slow.any() else np.flatnonzero(ok)[np.argmin(-vb[k][ok])]
    else:
        i = np.flatnonzero(ok)[0]
    return {"t": float(t[k[i]]), "t_end": float(t[k[i]] - lead), "z": float(z1[i]), "v": float(v1[i]),
            "a": float(a1[i]), "v_ball": float(vb[k[i]]), "acc_peak": float(peak[i]),
            "v_peak": float(np.abs(v[i]).max())}
