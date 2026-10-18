"""SERVO42D position mode (F5) on the motor shaft: web/sim/servo.js in Python.

The model fitted by mech/servo_fit.py (params in web/assets/servo.json).
Units: rad, rad/s, s. `step` returns the no-load acceleration command α_cmd;
the motor torque is J0·α_cmd, applied by the caller to the loaded shaft.
tests/test_balance_parts.py pins this port to the JS model step by step.

F5 frame semantics: speed (RPM) caps the speed reference, acc = 0 jumps the
reference to the target, acc > 0 runs a time-optimal trapezoid at p.acc ×
20000/(256 − acc) RPM/s (MKS formula, scale fitted) re-planned every step.
The drive's torque falls with speed (voltage limit): |α_cmd| ≤ min(A_MAX,
P/|ω|) with P = pacc while α_cmd·ω > 0 (accelerating), pbrk when braking;
with_vdc puts the dq motor's ceiling at a supply voltage on the accelerating
side instead (balance/motor_dq.py): the machine's, at MACHINE_VDC (the plant
and the host's dynamics); the fitted P is the bench's ~12 V, as web/sim/servo.js.
"""

from __future__ import annotations

import json
import math
from collections import deque
from pathlib import Path

import numpy as np

from .motor_dq import torque

RPM = 2 * math.pi / 60
DQ_RPM, DQ_N = 6000.0, 601  # the dq ceiling's table: 0–6000 RPM, every 10 RPM
MACHINE_VDC = 24.0  # V: the machine's SERVO42D supply (user, 2026-10-19); the bench's, 12 V by inference (motor_dq)
SERVO_JSON = Path(__file__).resolve().parent.parent / "web" / "assets" / "servo.json"


def load(path: Path = SERVO_JSON) -> tuple[dict, dict]:
    """(fitted params, fixed bench values incl. j0) from servo.json (`npm run servo`)."""
    js = json.loads(path.read_text())
    return js["params"], js["fixed"]


def _clip(x: float, lim: float) -> float:
    return min(max(x, -lim), lim)


def _sign(x: float) -> float:
    return (x > 0) - (x < 0)


def ceiling(p: dict, a: float, omega: float) -> float:
    """Acceleration ceiling (rad/s²) at shaft speed ω for a command of sign a."""
    if a * omega > 0 and "dq" in p:
        w, alpha = p["dq"]
        return min(p["amax"], float(np.interp(abs(omega), w, alpha)))
    return min(p["amax"], (p["pacc"] if a * omega > 0 else p["pbrk"]) / max(abs(omega), 1e-6))


def with_vdc(p: dict, fixed: dict, vdc: float) -> dict:
    """p with the dq motor's accelerating ceiling at supply `vdc` (V) in place
    of pacc/|ω| (tabulated to DQ_RPM; past it, its last value); braking keeps
    the fitted pbrk (the dq model reads the bench's braking 26–31 % low)."""
    if not vdc > 0:
        raise ValueError(f"with_vdc: supply {vdc} V")
    w = np.linspace(0.0, DQ_RPM * RPM, DQ_N)
    return {**p, "vdc": vdc, "dq": (w, torque(w, vdc, tau_cap=fixed["tau_max"]) / fixed["j0"])}


def f5_slew(acc: int) -> float:
    return math.inf if acc == 0 else 20000 / (256 - acc) * RPM


class Servo:
    """One drive. `td` overrides the fitted command delay (per-leg skew)."""

    def __init__(self, p: dict, theta0: float = 0.0, td: float | None = None):
        self.p, self.td = p, p["td"] if td is None else td
        self.queue: deque = deque()  # pending F5 commands until their delay has elapsed
        self.target, self.v, self.slew = theta0, math.inf, math.inf
        self.r, self.rd = theta0, 0.0

    def command(self, t: float, target: float, speed_rpm: float, acc: int) -> None:
        """F5 at time t: target (rad, motor shaft), speed (RPM), acc (0–255)."""
        self.queue.append((t + self.td, target, speed_rpm * RPM, f5_slew(acc) * self.p["acc"]))

    def step(self, t: float, theta: float, omega: float) -> float:
        """One DT step at time t from shaft state (θ, ω) -> α_cmd."""
        p, q = self.p, self.queue
        while q and q[0][0] <= t:
            _, self.target, self.v, self.slew = q.popleft()
        if self.slew == math.inf:
            self.r, self.rd = self.target, 0.0
        else:
            e = self.target - self.r
            vdes = _sign(e) * min(self.v, math.sqrt(2 * self.slew * abs(e)))
            self.rd += _clip(vdes - self.rd, self.slew * p["dt"])
            self.r += self.rd * p["dt"]
        w = _clip(p["kp"] * (self.r - theta) + p["ff"] * self.rd, self.v)
        a = p["kv"] * (w - omega)
        return _clip(a, ceiling(p, a, omega))
