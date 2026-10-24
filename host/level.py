"""The plate's hidden level error, learned online from the contacts the camera sees (deg; crank rad; mm, s).

The machine's encoder zeros are off by an unknown tilt: commanded pose 0, the plate stands at (roll, pitch)
δ (host/machine.py `level`: the zeros IK([0, 0, 0, δ, 0]) − IK(0); U(±1.5°) per axis in the Monte Carlo).
The host commands and believes poses it does not reach (host/host.py "an encoder zero error is invisible"),
so every strike leaves along a normal tilted by about δ: the near field's largest error (docs/return.md §6.3:
0.347 → 0.450 hit with the plate level).

The under-plate camera is on the base: the ball's flight shows no tilt. A contact does: the rebound's
direction is the law's (returning/strike.py `strike`) off the true normal. Each contact restitution.py
measures (its arcs' v_in, v_out and covariances at t*) is one observation of δ (`observe`): the plate's
pose then as planned, its true normal FK(IK(pose) + Z(δ) − trim) (Z: the zeros of a tilt δ at pose 0, the
host's own crank IK), v_out predicted by the law on v_in, the ball's spin 0 (a flight's first contact
only: the pitcher's throws have none, a bounce gives it some). An EKF in δ (2 deg), prior N(0, PRIOR²): the
innovation's covariance = v_out's + v_in's through the law + the law's own residual (LAW_SD) + the plate's
normal speed (SIG_U through 1 + e) + δ's; refused past GATE (χ², 3 dof).

What the estimate may not do: P never falls under FLOOR² (the law's residual is partly systematic, so it
does not average down), each throw adds Q² (`new_throw`: a recalibration, a knock, is relearned); the mean
is held to the prior's support ±LIMIT per axis; STREAK refusals in a row, or a mean that would leave the
support by more than 3 σ, forget it (`reset`: back to the prior, `diverged` counts). `trim` (cached) is the
crank offset the host corrects by (host/host.py Host.trim: reads + trim, sends − trim, the angles sent closing
on a pose within SENT of the setpoint), `ramp` moves the host's toward a target at RAMP rad/s (the host ramps
it, toward the estimate's for a mode that opts in (`trims`), else toward 0, while the mode allows (`may_trim`)).
"""

from __future__ import annotations

import numpy as np

from balance.kin import ZERO, CrankIK, pose_rotation
from returning.strike import Law, strike

PRIOR = 1.5 / np.sqrt(3)  # deg per axis: U(±1.5°)
LIMIT = 1.5  # deg per axis: the prior's support (the mean is held in it)
FLOOR = 0.05  # deg: P's floor per axis (LAW_SD's systematic part: a contact's ~0.1° does not average to 0)
Q = 0.03  # deg per throw: process noise
STREAK = 3  # refusals in a row that forget the estimate
LAW_SD = 10.0  # mm/s per axis: the law's residual on the plant (returning/fit.py 8–9 mm/s rms)
SIG_U = 20.0  # mm/s: the plate's normal speed against its plan's (restitution.py SIG_U)
GATE = 14.2  # χ², 3 dof (99.7 %)
RAMP = 0.05  # rad/s per crank: the trim's change (a 1.5° tilt's ~0.03 rad in ~0.6 s)
H = 0.05  # deg: δ's finite-difference step
SENT = (6.0, 4.0)  # mm, deg: the angles sent (q − trim) may put the plate's model this far off the setpoint (a
# ±1.5° zero error moves the workspace's extremes by ≤ 4.1 mm, 3.0°: tests/test_level.py), else the trim is dropped


def ramp(cur, want, dt: float):
    """cur moved toward want (None: zero) by at most RAMP·dt per crank; None once both are zero."""
    if cur is None and want is None:
        return None
    c = np.zeros_like(want) if cur is None else np.asarray(cur, float)
    w = np.zeros_like(c) if want is None else np.asarray(want, float)
    out = c + np.clip(w - c, -RAMP * dt, RAMP * dt)
    return None if want is None and not out.any() else out


class Level:
    def __init__(self, ik: CrankIK):
        self.ik = ik
        self.q0 = ik.solve(ZERO, np.zeros(ik.n))
        self.n, self.diverged, self.streak = 0, 0, 0
        self.rejected: dict = {}
        self.last: dict | None = None
        self._trim: tuple[bytes, np.ndarray] | None = None
        self.reset()

    def reset(self) -> None:
        self.mean = np.zeros(2)
        self.P = np.eye(2) * PRIOR ** 2
        self.streak = 0

    @property
    def sd(self) -> np.ndarray:
        return np.sqrt(np.diag(self.P))

    def zero(self, d) -> np.ndarray:
        """The crank offsets of a tilt d (deg) at pose 0: the encoders' zero error (host/machine.py `level`)."""
        return self.ik.solve([0.0, 0.0, 0.0, float(d[0]), float(d[1]), 0.0], self.q0) - self.q0

    def trim(self) -> np.ndarray:
        """zero(mean), solved once per mean (the host asks every tick)."""
        key = self.mean.tobytes()
        if self._trim is None or self._trim[0] != key:
            self._trim = (key, self.zero(self.mean))
        return self._trim[1]

    def normal(self, pose, d, trim) -> np.ndarray:
        """The plate's true normal commanded `pose` with zero error d (deg) and the host's `trim` (crank rad)."""
        q = self.ik.solve(pose, self.q0) + self.zero(d) - (0.0 if trim is None else trim)
        # (Newton alone: the chord on the ik's last Jacobian moved the fit in the 10th digit between the tick's ik and
        # the "calls" worker's copy, whose FK histories differ — tests/test_return_offtick.py)
        return pose_rotation(*self.ik.forward(q, np.asarray(pose, float), chord=False)[3:])[:, 2]

    def new_throw(self) -> None:
        self.P = self.P + np.eye(2) * Q ** 2

    def _no(self, why: str) -> bool:
        self.rejected[why] = self.rejected.get(why, 0) + 1
        self.streak += 1
        if self.streak >= STREAK:  # the contacts disagree with the estimate: forget it
            self.diverged += 1
            self.reset()
        return False

    def observe(self, m: dict, pose, u: float, law: Law, ball, trim) -> bool:
        """One contact (restitution.py measure's dict: v_in, v_out (mm/s) and their covariances C_in, C_out) on
        the plate at `pose` (planned, mm deg) moving at u (mm/s) along its normal; trim: the host's then."""
        trim = np.zeros(self.ik.n) if trim is None else np.asarray(trim, float)
        v_in, v_out = np.asarray(m["v_in"], float), np.asarray(m["v_out"], float)

        def out(d, v=v_in):
            n = self.normal(pose, d, trim)
            return strike(v * 1e-3, np.zeros(3), n, u * 1e-3, law, ball)["v"] * 1e3, n

        pred, n = out(self.mean)
        Hd = np.stack([(out(self.mean + H * e)[0] - out(self.mean - H * e)[0]) / (2 * H) for e in np.eye(2)], 1)
        Jv = np.stack([(out(self.mean, v_in + e)[0] - out(self.mean, v_in - e)[0]) / 2 for e in np.eye(3)], 1)
        e = float(law.e(-float((v_in - u * n) @ n) * 1e-3))
        S = (np.asarray(m["C_out"]) + Jv @ np.asarray(m["C_in"]) @ Jv.T + np.eye(3) * LAW_SD ** 2
             + np.outer(n, n) * ((1 + e) * SIG_U) ** 2)
        r = v_out - pred
        Sy = S + Hd @ self.P @ Hd.T
        chi2 = float(r @ np.linalg.solve(Sy, r))
        if chi2 > GATE:
            return self._no("gate")
        K = self.P @ Hd.T @ np.linalg.inv(Sy)
        mean = self.mean + K @ r
        P = (np.eye(2) - K @ Hd) @ self.P
        if np.any(np.abs(mean) > LIMIT + 3 * np.sqrt(np.diag(P))):  # far outside what a level error can be
            return self._no("bound")
        self.mean = np.clip(mean, -LIMIT, LIMIT)
        P = (P + P.T) / 2
        self.P = P + np.diag(np.maximum(FLOOR ** 2 - np.diag(P), 0))
        self.n += 1
        self.streak = 0
        self.last = {"t": m.get("t"), "chi2": chi2, "mean": self.mean.tolist(), "sd": self.sd.tolist()}
        return True
