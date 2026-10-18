"""Drive parameters of the plant, from the same sources as the mass model.

The gearbox spins the rotor, pulleys and belts; seen from the crank they are
one inertia, reflected through the stage losses (mech/model.py gearbox, the
port of web/sim/params.js mechModel, held to its recorded output):
    τ_crank = η·N·(τ_m − J·N·q̈)
Densities and the stage efficiency come from twin/materials.json, the
rotor inertia J0 from servo.json (the torque ceiling is J0·A_MAX).
"""

from __future__ import annotations

from mech.model import ASSUMED, gearbox


def drive(rig: dict, j0: float) -> dict:
    """{ratio N, efficiency η^stages, inertia kg·m² at the crank} of one leg's drive."""
    gb = gearbox(rig, ASSUMED.with_(j0=j0))
    return {k: gb[k] for k in ("ratio", "efficiency", "inertia")}
