"""SERVO42D position mode (F5) on the motor shaft: the retired JS servo model, in Python.

The model fitted to the bench's recordings (params in hw/servo.json; docs/hardware/servo42d-model.md §9 names the fit's code).
Units: rad, rad/s, s. `step` returns the no-load acceleration command α_cmd;
the motor torque is J0·α_cmd, applied by the caller to the loaded shaft.
tests/test_balance_parts.py pins this port to the JS model step by step.

F5 frame semantics: speed (RPM) caps the speed reference, acc = 0 jumps the
reference to the target, acc > 0 runs a time-optimal trapezoid at p.acc ×
20000/(256 − acc) RPM/s (MKS formula, scale fitted) re-planned every step.
The drive's torque falls with speed (voltage limit): |α_cmd| ≤ min(A_MAX,
P/|ω|) with P = pacc while α_cmd·ω > 0 (accelerating), pbrk when braking;
with_vdc puts the dq motor's ceiling at a supply voltage instead
(hw/motor_dq.py): the machine's, at MACHINE_VDC (the plant and the
host's dynamics, the retired scripted machine, mech/rigid.py's runs); the fitted P
is the bench's supply (12–14 V by inference: `Plant(vdc=None)`, the rigid
model's recorded JS parity).
"""

from __future__ import annotations

import json
import math
from collections import deque
from pathlib import Path

import numpy as np

from core import paths
from hw.motor_dq import datasheet, kt_bench, torque

RPM = 2 * math.pi / 60
DQ_RPM, DQ_N = 6000.0, 601  # the dq ceiling's table: 0–6000 RPM, every 10 RPM
F5_RPM_MAX = 3000  # the F5 speed field's range in vFOC (manual 05: uint16 0–3000; CLOSE 1500, OPEN 400)
K8_RPM = 1500.0  # unloaded, the bench's supply: above it the speed loop limit-cycles ±20–25 % (id3 §5, K8)
MACHINE_VDC = 24.0  # V: the machine's SERVO42D supply (user, 2026-10-19); the bench's, 12–14 V by inference (motor_dq)
# The machine's motor-speed cap (RPM), its one owner: rpm_cap at MACHINE_VDC (K8's onset scaled with
# the supply, less 5 %; tests/test_rpm_cap.py keeps it equal): the live session's F5 speed field,
# Dynamics.rpm_max's default (host/machine/machine.py, host/rules/plan.py), mech JSON's and the design studies' speed limit
RPM_MAX = 2500.0
SERVO_JSON = paths.ROOT / "hw" / "servo.json"


def load(path: Path = SERVO_JSON) -> tuple[dict, dict]:
    """(fitted params, fixed bench values incl. j0 and the supply the bench
    implies, bench_vdc) from hw/servo.json."""
    js = json.loads(path.read_text())
    fixed, dq = js["fixed"], js.get("dq")
    if dq is None:
        return js["params"], fixed  # with_vdc refuses it
    if dq.get("kt") != kt_bench(fixed):
        raise RuntimeError(
            f"{path.name}: its dq fit is not on the bench's Kt (stale): fit it again (docs/hardware/servo42d-model.md §9)"
        )
    if dq.get("datasheet") != datasheet():  # R, L, poles, i_max set the ceilings (and bench_vdc, the rpm cap)
        raise RuntimeError(
            f"{path.name}: its dq fit is on other motor constants than hw/motor_dq.py ({dq.get('datasheet')} vs {datasheet()}): fit it again (docs/hardware/servo42d-model.md §9)"
        )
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
        raise RuntimeError("with_vdc: hw/servo.json has no dq fit")
    w = np.linspace(0.0, DQ_RPM * RPM, DQ_N)
    kt, cap, j0 = kt_bench(fixed), fixed["tau_max"], fixed["j0"]
    acc = _by_rows(lambda x: torque(x, vdc, kt, tau_cap=cap), w) / j0
    scale = _by_rows(lambda x: torque(x, vdc, kt, braking=True), w) / _by_rows(
        lambda x: torque(x, fixed["bench_vdc"], kt, braking=True), w
    )
    brk = np.minimum(p["pbrk"] / np.maximum(w, 1e-6) * scale, p["amax"])
    return {**p, "vdc": vdc, "dq": (float(w[1]), acc.tolist(), brk.tolist())}


DQ_BLOCK = (
    64  # speeds per block in with_vdc: torque is row by row, so blocks give the same bits (tests/test_servo_vdc.py)
)


def _by_rows(f, w: np.ndarray) -> np.ndarray:
    """f(w) in blocks of DQ_BLOCK speeds, joined. torque's grid is one row per speed (its max runs along the current axis, never across
    rows), so each row is the same bits as in one call; the whole table's temporaries (601 × 801 doubles, 3.8 MB each, a dozen of them)
    were ~30 MB of freed memory the process held until the allocator returned it (12-11: the emulator's footprint at startup)."""
    return np.concatenate([f(w[i : i + DQ_BLOCK]) for i in range(0, len(w), DQ_BLOCK)])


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
    within the F5 speed field."""
    return float(min(F5_RPM_MAX, 100 * math.floor(0.95 * smooth_rpm(p, fixed) / 100)))


STALL_MARGIN = 3  # 0x9D's error over the steady lag at the cap (servo42d-model L6: ≥ 3×)


def stall_err(kp: float, tick: float, rpm: float = RPM_MAX) -> float:
    """0x9D's error (rad, motor shaft) the G474 sets (firmware/g474/machines/stewart/machine.h FW_STALL_ERR, tests/test_rpm_cap.py keeps them
    equal): STALL_MARGIN × the steady lag running at the cap `rpm` with F5 acc = 0 — the speed loop's ω/KP behind the reference,
    plus the F5 staircase's half step ω·tick/2 — up to a whole degree (the bench's start value 23° tripped past ~1350 RPM sustained,
    inside the 2500 cap). BENCH: verify under load at 24 V (servo42d-model L6: the normal max lag, × 3)."""
    w = rpm * RPM
    return math.radians(math.ceil(math.degrees(STALL_MARGIN * w * (1 / kp + tick / 2))))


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
