"""The SERVO42D's motor as a dq machine: its torque ceiling against speed
from the supply voltage, in place of the fitted constant-power cap P/|ω|.

The kit motor is a standard NEMA17 40 mm body; three vendors agree
(JK42HS40-1704, 17HS4401S, GM42HS40-1704): 1.7 A/phase, R 1.5–1.65 Ω,
L 2.8–3.2 mH, holding 0.40–0.43 N·m (Kt ≈ 0.235 N·m/A), 50 pole pairs,
rotor J 54 g·cm² (DATASHEET; not measured on our motor). A two-phase hybrid
stepper under FOC is a surface PM machine (Ld = Lq = L), electrical speed
ωe = 50·ω:
    v_d = R·i_d − ωe·L·i_q,   v_q = R·i_q + ωe·(L·i_d + ψ),   τ = Kt·i_q,  ψ = Kt/50,
with |i| ≤ I (the drive's current setting, the bench's 3000 mA) and
|v| ≤ Vdc (each phase's full bridge: ASSUMED, sinusoidal, no overmodulation),
field weakening (i_d ≤ 0) where it buys i_q. Steady state (di/dt not
modeled: the bench's ramps last 27–80 ms against L/R ≈ 2 ms). Torque is
also held to the fitted cap tau_max (0.387 N·m: the bench saturates above
2 A, the holding rating's iron). Braking (τ against ω) has the back-EMF on
its side: the same equations, the other sign of i_q.

`implied_vdc` fits Vdc to the bench's accelerating speed–torque points
(n4, ≥ 500 RPM, mech/servo_bench.py; mech/servo_fit.py records it in
servo.json "dq"): 11.8 V, RMS 2.5 %; the braking points it did not see
come out 26–31 % low (regeneration is not this model's). The live model
keeps the fitted P/|ω|; `Plant(vdc=…)` puts this ceiling on the
accelerating side (balance/servo.py with_vdc). A hypothesis the bench's
supply voltage settles (the fit's Vdc vs the supply's), and then the
machine's planned Vdc.
"""

from __future__ import annotations

import numpy as np

POLES = 50  # pole pairs (1.8° full step)
R = 1.575  # Ω, mid of the datasheets' 1.5–1.65
L = 3.0e-3  # H, mid of 2.8–3.2 mH
KT = 0.235  # N·m/A: 0.40 N·m holding at 1.7 A
J_ROTOR = 54.0  # g·cm², datasheet (the bench's J0 is 128: docs/mechanics.md §6 E1)
I_MAX = 3.0  # A, the bench's (and the machine's) current setting
ID_GRID = 801  # field-weakening search over i_d ∈ [−I, 0]


def torque(omega, vdc: float, braking: bool = False, i_max: float = I_MAX, tau_cap: float = np.inf) -> np.ndarray:
    """Largest |τ| (N·m) at motor speed |ω| (rad/s): accelerating (τ with ω)
    or braking (τ against it)."""
    w = np.atleast_1d(np.abs(np.asarray(omega, float)))[:, None] * POLES
    psi, i_d = KT / POLES, np.linspace(-i_max, 0.0, ID_GRID)[None, :]
    c = w * (L * i_d + psi)
    # (R·i_d − ωe·L·i_q)² + (R·i_q + c)² ≤ Vdc²: a·i_q² + 2b·i_q + k ≤ 0
    a = (w * L) ** 2 + R * R
    b = R * c - R * i_d * w * L
    k = (R * i_d) ** 2 + c * c - vdc * vdc
    disc = b * b - a * k
    root = np.sqrt(np.maximum(disc, 0.0))
    lim = np.sqrt(np.maximum(i_max * i_max - i_d * i_d, 0.0))
    if braking:
        q = np.minimum(np.maximum((-b - root) / a, -lim), 0.0)  # the most negative i_q within both
        q = np.where((disc >= 0) & ((-b + root) / a >= q), -q, 0.0)
    else:
        q = np.minimum((-b + root) / a, lim)
        q = np.where(disc >= 0, np.maximum(q, 0.0), 0.0)
    return np.minimum(KT * q.max(axis=1), tau_cap)


def implied_vdc(points: list[dict], tau_cap: float, grid=np.arange(6.0, 48.01, 0.05)) -> dict:
    """Vdc fitting the accelerating points (relative RMS), and the braking
    points it predicts. points: {kind up|down, rpm, tau} (servo_bench.speed_torque)."""
    up = [p for p in points if p["kind"] == "up"]
    down = [p for p in points if p["kind"] == "down"]

    def rel(ps, v, braking):
        w = np.array([p["rpm"] for p in ps]) * np.pi / 30
        tau = np.array([p["tau"] for p in ps])
        return torque(w, v, braking, tau_cap=tau_cap) / tau - 1

    rms = [float(np.sqrt(np.mean(rel(up, v, False) ** 2))) for v in grid]
    v = float(grid[int(np.argmin(rms))])
    return {"vdc": round(v, 2), "rms_up": min(rms), "rms_down": float(np.sqrt(np.mean(rel(down, v, True) ** 2))),
            "up": rel(up, v, False).round(3).tolist(), "down": rel(down, v, True).round(3).tolist()}
