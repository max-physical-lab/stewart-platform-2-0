"""Drive parameters of the plant, from the same sources as the JS sim.

The gearbox spins the rotor, pulleys and belts; seen from the crank they are
one inertia, reflected through the stage losses (web/sim/params.js
mechModel driveInertia, ported here; tests pin the two equal):
    τ_crank = η·N·(τ_m − J·N·q̈)
Densities and the stage efficiency come from web/sim/materials.json, the
rotor inertia J0 from servo.json (the torque ceiling is J0·A_MAX).
"""

from __future__ import annotations

import math

from twin.mass import MATERIALS

KG_M3 = 1000  # per g/cm³

# A disabled drive's shaft (motor side): a hybrid stepper's detent, period one
# full step (200/turn), and Coulomb friction (smoothed below OMEGA_C, so it
# cannot hold a static load: it creeps at ω_c·atanh(load/F) — a stiction
# model must replace it when a real value comes). Reflected to the crank
# back-driving: × N/η (right for friction, which only takes power; the detent
# also gives it back, where the gear passes it forward at N·η: to split by
# the sign of power once DETENT is real). PLACEHOLDERS, both 0 until measured (mechanics.md E5):
# 0 is the worst case for safety (a released platform falls freely). On
# this plant gravity loads each crank at pose 0 with 0.146 N·m, which back-
# drives the motor past G·η/N = 0.0082 N·m; the bench's starting friction,
# 40–70 mA × 0.19 N·m/A ≈ 8–13 mN·m (id3 §7, under power), straddles it:
# whether the real machine falls or holds when released is open.
DETENT, DETENTS = 0.0, 200
FRICTION, OMEGA_C = 0.0, 0.5  # N·m, rad/s


def drive(rig: dict, j0: float) -> dict:
    """{ratio N, efficiency η^stages, inertia kg·m² at the crank} of one leg's drive."""
    gb = rig.get("gearbox")
    if not gb:
        raise ValueError("rig.json has no gearbox (build with cad/full_gearbox.step)")
    eta, s1, s2 = MATERIALS["stage_efficiency"], *gb["stages"]
    matte = MATERIALS["print"]["density"] * MATERIALS["print"]["fill"] * KG_M3
    belt_rho = MATERIALS["density"]["belt"] * KG_M3

    def axis(group: str) -> float:  # printed pulleys, kg·m² about their axis
        return matte * 1e-15 * gb["groups"][group]["I_axis_mm5"]

    def belt(s: dict) -> float:  # a belt moves at its small pulley's pitch speed: m·r²
        return belt_rho * 1e-9 * s["belt_mm3"] * (s["z_drive"] * s["pitch_mm"] * 1e-3 / (2 * math.pi)) ** 2

    n, n2 = gb["ratio"], s2["ratio"]
    inertia = (eta ** 2 * n ** 2 * (j0 + axis("motor") + belt(s1))
               + eta * n2 ** 2 * (axis("intermediate") + belt(s2)))
    return {"ratio": n, "efficiency": eta ** len(gb["stages"]), "inertia": inertia}
