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
with_vdc puts the dq motor's ceiling at a supply voltage instead
(balance/motor_dq.py): the machine's, at MACHINE_VDC (the plant and the
host's dynamics, mech/sim.py's machine, mech/rigid.py's runs); the fitted P
is the bench's supply (12–14 V by inference: `Plant(vdc=None)`, the rigid
model's recorded JS parity).
"""

from __future__ import annotations

import json
import math
import os
from collections import deque
from pathlib import Path

import numpy as np

from .motor_dq import datasheet, kt_bench, torque

RPM = 2 * math.pi / 60
DQ_RPM, DQ_N = 6000.0, 601  # the dq ceiling's table: 0–6000 RPM, every 10 RPM
F5_RPM_MAX = 3000  # the F5 speed field's range in vFOC (manual 05: uint16 0–3000; CLOSE 1500, OPEN 400)
K8_RPM = 1500.0  # unloaded, the bench's supply: above it the speed loop limit-cycles ±20–25 % (id3 §5, K8)
MACHINE_VDC = 24.0  # V: the machine's SERVO42D supply (user, 2026-10-19); the bench's, 12–14 V by inference (motor_dq)
# The machine's motor-speed cap (RPM), its one owner: rpm_cap at MACHINE_VDC (K8's onset scaled with
# the supply, less 5 %; tests/test_rpm_cap.py keeps it equal): the live session's F5 speed field,
# Dynamics.rpm_max's default (host/machine.py, host/plan.py), mech.json's and the design studies' speed limit
RPM_ENV = "SP2_RPM_MAX"  # a what-if (RPM): the host's cap in place of rpm_cap's (docs/mechanics.md §4, the ratio lever)


def rpm_whatif() -> float | None:
    """The motor-speed cap SP2_RPM_MAX puts in force (within the F5 field), None as built: RPM_MAX and rpm_cap
    both answer it, so every reader (the F5 speed field, Dynamics.rpm_max, the Catch planners' caps) agrees."""
    v = os.environ.get(RPM_ENV, "").strip()
    if not v:
        return None
    x = float(v)
    if not 0 < x <= F5_RPM_MAX:
        raise ValueError(f"{RPM_ENV}={v}: the F5 speed field is 0–{F5_RPM_MAX} RPM")
    return x


RPM_BUILT = 2500.0  # rpm_cap's at MACHINE_VDC, as built (tests/test_rpm_cap.py)
RPM_MAX = rpm_whatif() or RPM_BUILT
SERVO_JSON = Path(__file__).resolve().parent.parent / "web" / "assets" / "servo.json"


def load(path: Path = SERVO_JSON) -> tuple[dict, dict]:
    """(fitted params, fixed bench values incl. j0 and the supply the bench
    implies, bench_vdc) from servo.json (`npm run servo`)."""
    js = json.loads(path.read_text())
    fixed, dq = js["fixed"], js.get("dq")
    if dq is None:
        return js["params"], fixed  # with_vdc refuses it
    if dq.get("kt") != kt_bench(fixed):
        raise RuntimeError(f"{path.name}: its dq fit is not on the bench's Kt (stale): run `npm run servo`")
    if dq.get("datasheet") != datasheet():  # R, L, poles, i_max set the ceilings (and bench_vdc, the rpm cap)
        raise RuntimeError(f"{path.name}: its dq fit is on other motor constants than balance/motor_dq.py "
                           f"({dq.get('datasheet')} vs {datasheet()}): run `npm run servo`")
    return js["params"], {**fixed, "bench_vdc": dq["vdc"]}


def _clip(x: float, lim: float) -> float:
    return min(max(x, -lim), lim)


def _sign(x: float) -> float:
    return (x > 0) - (x < 0)


def ceiling(p: dict, a: float, omega: float) -> float:
    """Acceleration ceiling (rad/s²) at shaft speed ω for a command of sign a."""
    w = abs(omega)
    if "dq" in p:
        dw, acc, brk = p["dq"]
        table, x = acc if a * omega > 0 else brk, w / dw
        last = len(table) - 1
        if x >= last:  # past the table: its last power, held
            return min(p["amax"], table[last] * last / x)
        i = int(x)
        return min(p["amax"], table[i] + (x - i) * (table[i + 1] - table[i]))
    return min(p["amax"], (p["pacc"] if a * omega > 0 else p["pbrk"]) / max(w, 1e-6))


def with_vdc(p: dict, fixed: dict, vdc: float) -> dict:
    """p with the dq motor's ceiling at supply `vdc` (V), tabulated every
    DQ_RPM/(DQ_N − 1) to DQ_RPM (past it, the last power held): accelerating, the
    dq ceiling itself (the bench's Kt, the iron's cap); braking, the fitted
    pbrk/|ω| scaled by the dq brake at `vdc` over the dq brake at the supply
    the bench implies (the dq model reads the bench's braking ~36 % low, so
    only its voltage sensitivity is borrowed)."""
    if not vdc > 0:
        raise ValueError(f"with_vdc: supply {vdc} V")
    if "bench_vdc" not in fixed:
        raise RuntimeError("with_vdc: servo.json has no dq fit: run `npm run servo`")
    w = np.linspace(0.0, DQ_RPM * RPM, DQ_N)
    kt, cap, j0 = kt_bench(fixed), fixed["tau_max"], fixed["j0"]
    acc = torque(w, vdc, kt, tau_cap=cap) / j0
    scale = torque(w, vdc, kt, braking=True) / torque(w, fixed["bench_vdc"], kt, braking=True)
    brk = np.minimum(p["pbrk"] / np.maximum(w, 1e-6) * scale, p["amax"])
    return {**p, "vdc": vdc, "dq": (float(w[1]), acc.tolist(), brk.tolist())}


def at_j0(p: dict, fixed: dict, j0: float) -> dict:
    """p for a rotor inertia j0 (kg·m²) other than the bench's: the cascade is in
    α units, so its torque and power ceilings rescale (and a dq table is
    rebuilt at its supply) while its gains do not."""
    q = {**p, "amax": fixed["tau_max"] / j0, "pacc": fixed["p_acc_W"] / j0, "pbrk": fixed["p_brk_W"] / j0}
    return with_vdc(q, {**fixed, "j0": j0}, p["vdc"]) if "dq" in p else q


def smooth_rpm(p: dict, fixed: dict) -> float:
    """Motor RPM up to which the drive runs smooth at p's supply: K8's 1500 at the
    bench's (12–14 V class; id3 §5 reads the limit cycle as voltage saturation:
    2000 RPM ±20 % at 68 Hz, 3000 ±25 % at 28 Hz, its frequency falling with
    speed, worse at lower current), scaled with the supply (the back-EMF is
    ∝ ω, so the voltage margin runs out at ∝ Vdc). ASSUMED: measured unloaded
    at one supply only; the bench test that settles it is servo42d-model.md L5
    at 24 V under load. Not modeled above it: the plant follows the dq ceiling."""
    return K8_RPM if "vdc" not in p else K8_RPM * p["vdc"] / fixed["bench_vdc"]


def rpm_cap(p: dict, fixed: dict) -> float:
    """The host's motor-speed cap (RPM): 5 % under smooth_rpm, on a 100 RPM grid,
    within the F5 speed field (SP2_RPM_MAX's where it is set: rpm_whatif)."""
    if (w := rpm_whatif()) is not None:
        return w
    return float(min(F5_RPM_MAX, 100 * math.floor(0.95 * smooth_rpm(p, fixed) / 100)))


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
