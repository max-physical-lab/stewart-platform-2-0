"""The rigid motor-to-platform model (the retired JS sim, ported to Python): what a design
variant runs on until it has a machine (an MJCF) of its own.

  host loop (rate Hz):  setpoint pose -> crank targets (IK) -> F5(N·q*, speed, acc);
                        sent at the first servo step at or after each 1/rate
                        tick (exact mean rate, jitter < DT)
  servo (DT):           α_cmd from the fitted cascade (hwc/motor/emu/servo.py), torque J0·α_cmd
  drive:                rigid belts, crank torque η·N·J0·α_cmd, rotor + pulleys
                        reflected (twin/massmodel.py drive_inertia)
  mechanism (model period, 1 ms by default): M(q), g(q), h(q, q̇) at the
                        current state (mech/dynamics.py)
  disturbance:          external wrench w(t) on the platform (N, N·m about the
                        pose's angle axes) -> crank torques Jxᵀ·w
  integration (DT):     M q̈ = τ − g − h + Jxᵀ·w, semi-implicit Euler

Unlike the full machine model (since removed) every F5 takes effect after a fixed delay
per leg, on time: no drive clocks, no USB, no firmware. The run starts at rest
at `home`; motor angles are relative to it (the encoder zero taken there).
"""

from __future__ import annotations

import numpy as np

from hwc.motor.emu.servo import Servo, ceiling
from space.tracked_platform import Platform

from .dynamics import SI, Dynamics
from twin.massmodel import Mech


def _every(period: float, dt: float, what: str) -> int:
    """A whole number of DT steps, or refuse."""
    k = round(period / dt)
    if k < 1 or abs(k * dt - period) > 1e-9 * period + 1e-12:
        raise ValueError(f"{what} {period} s is not a multiple of the servo step {dt} s")
    return k


class RigidSim:
    """home: the pose the run starts at rest at; td: per-leg command delays (s), default
    the fit's; setpoint(t) -> pose the host streams at its tick t; disturb(t) -> wrench
    [Fx,Fy,Fz N, Mx,My,Mz N·m] or None; torque peak/roughness counted from t >= stats_from."""

    def __init__(
        self,
        P: Platform,
        mech: Mech,
        servo: dict,
        home,
        setpoint=None,
        rate: float = 400,
        speed: float = 3000,
        acc: int = 0,
        td=None,
        disturb=None,
        model_period: float = 1e-3,
        stats_from: float = 0.0,
    ):
        home = np.asarray(home, float)
        if home.shape != (6,) or not np.isfinite(home).all():
            raise ValueError(f"home {home}: want a pose of 6 numbers")
        self.P, self.mech, self.servo, self.dyn = P, mech, servo, Dynamics(P, mech)
        self.n, self.N, self.dt = len(P.mounts[0]), mech.ratio, servo["dt"]
        if not 0 < rate <= 1 / self.dt:
            raise ValueError(f"host rate {rate} Hz: need 0 < rate <= {1 / self.dt}")
        self.rate, self.speed, self.acc, self.stats_from = rate, speed, acc, stats_from
        self.setpoint = setpoint or (lambda t: home)
        self.disturb, self.J0, self.eta = disturb, mech.rotor_inertia, mech.efficiency
        self.model_every = _every(model_period, self.dt, "model period")
        P.reset()
        start = P.solve(home)
        if not start.ok:
            raise ValueError(f"home {list(home)} unreachable (legs {np.flatnonzero(~start.legs_ok).tolist()})")
        self.q0 = start.q[:, 0].copy()  # crank angles at home
        self.servos = [Servo(servo, 0.0, None if td is None else td[i]) for i in range(self.n)]
        self.q, self.qd, self.pose = self.q0.copy(), np.zeros(self.n), home.copy()
        self._model()
        self.wrench, self.ext = None, np.zeros(self.n)
        self.next_host, self.s, self.last_model = 0.0, 0, 0
        self.target, self.qT, self.alpha = home.copy(), self.q0.copy(), np.zeros(self.n)
        # torque statistics over every DT step (samples alone alias with the host rate)
        self._reset_envelope()
        self.peak = self.load = self.rough = 0.0
        self.rough_n, self.prev = 0, None

    def _model(self) -> None:
        m = self.dyn.model(self.pose, self.qd)
        self.M, self.g, self.h, self.Jx, self.Jq = m["M"], m["g"], m["h"], m["Jx"], m["Jq"]
        self.Minv = np.linalg.inv(self.M)

    def _reset_envelope(self) -> None:
        self.lo, self.hi, self.ld = np.full(self.n, np.inf), np.full(self.n, -np.inf), np.zeros(self.n)

    def _crank_target(self, pose) -> np.ndarray:
        q = self.dyn.crank_q(pose)
        if q is None:
            raise ValueError(f"target pose {list(pose)} unreachable")
        return q

    def _fk_ahead(self, span: float) -> np.ndarray:
        """FK of the current cranks from the last model's pose extrapolated over span s."""
        xd = self.Jx @ self.qd
        return self.dyn.fk(self.q, self.pose + (xd / SI) * span)

    def step(self) -> None:
        """One servo step at t = s·DT."""
        t, N, dt, p = self.s * self.dt, self.N, self.dt, self.servo
        if t >= self.next_host - 1e-12:
            self.next_host += 1 / self.rate
            self.target = np.asarray(self.setpoint(t), float)
            self.qT = self._crank_target(self.target)
            for i, sv in enumerate(self.servos):
                sv.command(t, float(N * (self.qT[i] - self.q0[i])), self.speed, self.acc)  # Servo wants floats
        q, qd = self.q.tolist(), self.qd.tolist()
        a = self.alpha
        for i, sv in enumerate(self.servos):
            a[i] = sv.step(t, N * (q[i] - self.q0[i]), N * qd[i])
        tm = self.J0 * a
        li = np.array([abs(a[i]) / ceiling(p, a[i], N * qd[i]) for i in range(self.n)])
        np.minimum(self.lo, tm, out=self.lo)
        np.maximum(self.hi, tm, out=self.hi)
        np.maximum(self.ld, li, out=self.ld)
        if t >= self.stats_from:
            self.peak = max(self.peak, float(np.abs(tm).max()))
            self.load = max(self.load, float(li.max()))
            if self.prev is not None:
                self.rough += float((((tm - self.prev) / dt) ** 2).sum())
                self.rough_n += self.n
        self.prev = tm
        tau = self.eta * N * self.J0 * a - self.g - self.h + self.ext
        self.qd = self.qd + (self.Minv @ tau) * dt
        self.q = self.q + self.qd * dt
        if self.s % self.model_every == 0:
            self.pose = self._fk_ahead(self.model_every * dt)
            self.last_model = self.s
            self.P.solve(self.pose)  # keep IK branches with the real configuration
            self._model()
            self.wrench = None if self.disturb is None else self.disturb(t)
            self.ext = np.zeros(self.n) if self.wrench is None else self.Jx.T @ np.asarray(self.wrench, float)
        self.s += 1

    def state(self) -> dict:
        """The state after the last step; crank angles relative to home."""
        s = self.s - 1
        pose = self.pose if self.last_model == s else self._fk_ahead((s - self.last_model) * self.dt)
        return {
            "t": s * self.dt,
            "target": self.target.tolist(),
            "pose": list(map(float, pose)),
            "q": (self.q - self.q0).tolist(),
            "qTarget": (self.qT - self.q0).tolist(),
            "qd": self.qd.tolist(),
            "motorTorque": (self.J0 * self.alpha).tolist(),
            "gravity": self.g.tolist(),
            "velocityTorque": self.h.tolist(),
            "wrench": None if self.wrench is None else list(self.wrench),
        }

    def take_envelope(self) -> dict:
        """Per leg since the previous call: [min, max] motor torque and the peak drive load."""
        out = {"range": np.stack([self.lo, self.hi], 1).tolist(), "load": self.ld.tolist()}
        self._reset_envelope()
        return out

    def stats(self) -> dict:
        return {
            "peakTorque": self.peak,
            "peakLoad": self.load,
            "torqueRateRms": float(np.sqrt(self.rough / max(1, self.rough_n))),
        }


def simulate(
    P: Platform,
    mech: Mech,
    servo: dict,
    home,
    trajectory,
    duration: float,
    settle: float = 0.3,
    log_every: float = 1e-3,
    push=None,
    **opts,
) -> dict:
    """A whole run: settle at home, then follow home + trajectory(t) for `duration`, a
    push (wrench, t0, t1) from t0 to t1 s into it; log every log_every (t from the
    trajectory's start) -> {log, ratio, q0, saturation, stats}."""
    home = np.asarray(home, float)

    def setpoint(t):
        return home.copy() if t - settle < 0 else home + np.asarray(trajectory(t - settle), float)

    disturb = None
    if push is not None:
        w, t0, t1 = push
        disturb = lambda t: list(w) if t - settle >= 0 and t0 <= t - settle < t1 else None
    sim = RigidSim(P, mech, servo, home, setpoint, disturb=disturb, stats_from=settle, **opts)
    k = _every(log_every, sim.dt, "log period")
    log = []
    for s in range(round((settle + duration) / sim.dt) + 1):
        sim.step()
        if s % k == 0:
            st, env = sim.state(), sim.take_envelope()
            row = {
                "t": st["t"] - settle,
                **{key: st[key] for key in ("target", "pose", "q", "qTarget", "qd", "motorTorque")},
                "torqueRange": env["range"],
                "load": env["load"],
                "gravity": st["gravity"],
                "velocityTorque": st["velocityTorque"],
            }
            if push is not None:
                row["wrench"] = st["wrench"]
            log.append(row)
    return {
        "log": log,
        "ratio": sim.N,
        "q0": sim.q0.tolist(),
        "saturation": sim.J0 * servo["amax"],
        "stats": sim.stats(),
    }
