"""The stream filter's crank-acceleration cap, as the runtime guard reads it (X76; host/accel_check.py AccelGuard, the X68 cap).

The filter's kernel holds |J·a| to the cap at the J of its last budget refresh (host/setpoint_kernel.py). The guard reads the
commanded crank itself, at the tick: the second difference of the IK's angles over (dt + dt_prev)/2. The two differ by the
velocity term (q̈ = J·a + vᵀHv: up to 3.9 % of the cap over 60 random streams, 11-30) and by J moving between refreshes, so a
stream at the cap ran over it (5,002 deg/s²) and the guard stopped the host. Here the step the kernel made is read the guard's way,
on the same IK (CrankIK.reach: the angles are the pose's alone once every leg closes), and where it is over, the step's change of
velocity is scaled back (v_prev + λ·(v − v_prev), λ ∈ [0, 1]) until it is within: exact by construction, no margin.
λ = 0 keeps the velocity (only the velocity term acts): it stays within as long as vᵀHv alone does, measured ≤ 3.9 % of the cap at
the filter's speed ceiling W over 60 random streams (11-30): a step over it at λ = 0 is taken there and the guard decides (evidence, not
a proof: a ceiling on W from H would make it one). The kernel's |J·a| cap stays as the predictor: this check only trims its last
0.1–4 % (20 IK at 2.8 µs a tick that binds, against the 1,250 µs tick).
"""

from __future__ import annotations

import numpy as np

ITERS = 20  # bisection steps on λ (lo is always the feasible end: fewer steps only leave 2⁻²⁰ of the step's change unused)


class CrankCap:
    """reach(pose, prev) -> (q rad, ok): the platform's IK (balance.kin.CrankIK.reach); cap: rad/s² (Budget.a_crank); rate: the
    host tick (Hz), the step a taken-over velocity is read over."""

    def __init__(self, reach, cap: float, rate: float):
        self.reach, self.cap, self.h = reach, float(cap), 1 / float(rate)
        self.q: np.ndarray | None = None  # the crank at the filter's pose
        self.qv = np.zeros(6)  # the crank's velocity over the last step (rad/s)
        self.dt = 0.0  # that step's dt

    def reset(self, x, v) -> None:
        """Taken over at pose x with pose velocity v: the crank there, and its velocity as the last tick's step would have made it."""
        h = self.h
        q, ok = self.reach(np.asarray(x, float), None)
        self.q = q if ok.all() else None
        self.qv, self.dt = np.zeros(6), h  # at rest the tick before (the host held it), as the guard read it
        if self.q is not None and np.any(v):
            back, ok = self.reach(np.asarray(x, float) - np.asarray(v, float) * h, self.q)
            if ok.all():
                self.qv, self.dt = (self.q - back) / h, h

    def _acc(self, q1: np.ndarray, dt: float) -> float:
        """The guard's reading (rad/s²) of a step to q1 over dt: |Δv| / ((dt + dt_prev)/2), its largest leg."""
        assert self.q is not None
        if self.dt <= 0:
            return 0.0  # no velocity reference yet (the guard's first two ticks)
        return float(np.abs((q1 - self.q) / dt - self.qv).max() / ((dt + self.dt) / 2))

    def fit(self, x0, v0, x1, v1, dt: float) -> tuple[np.ndarray, np.ndarray]:
        """The kernel's step x0, v0 -> x1, v1 over dt, within the cap as the guard reads it (x, v)."""
        if dt <= 0 or self.q is None:
            return x1, v1
        q1, ok = self.reach(x1, self.q)
        if ok.all() and self._acc(q1, dt) > self.cap:
            lo, hi = 0.0, 1.0
            for _ in range(ITERS):
                lam = (lo + hi) / 2
                q, ok = self.reach(x0 + (v0 + lam * (v1 - v0)) * dt, self.q)
                if ok.all() and self._acc(q, dt) <= self.cap:
                    lo = lam
                else:
                    hi = lam
            v1 = v0 + lo * (v1 - v0)
            x1 = x0 + v1 * dt
            q1, ok = self.reach(x1, self.q)
        if ok.all():
            self.qv, self.dt, self.q = (q1 - self.q) / dt, dt, q1
        return x1, v1
