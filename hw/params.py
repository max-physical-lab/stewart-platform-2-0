"""Drive parameters of the plant, from the same sources as the mass model.

The gearbox spins the rotor, pulleys and belts; seen from the crank they are
one inertia, reflected through the stage losses (twin/massmodel.py gearbox, the
port of the retired JS mechModel, held to its recorded output):
    τ_crank = η·N·(τ_m − J·N·q̈)
Densities and the stage efficiency come from twin/materials.json, the
rotor inertia J0 from servo.json (the torque ceiling is J0·A_MAX).
"""

from __future__ import annotations

from twin.massmodel import ASSUMED, gearbox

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
    gb = gearbox(rig, ASSUMED.with_(j0=j0))
    return {k: gb[k] for k in ("ratio", "efficiency", "inertia")}
