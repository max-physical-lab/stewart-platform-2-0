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
