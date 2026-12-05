"""Drive parameters of the plant, from the same sources as the mass model.

The gearbox spins the rotor, pulleys and belts; seen from the crank they are
one inertia, reflected through the stage losses (twin/massmodel.py gearbox, the
port of the retired JS mechModel, held to its recorded output):
    τ_crank = η·N·(τ_m − J·N·q̈)
Densities and the stage efficiency come from twin/materials.json, the
rotor inertia J0 from servo JSON (the torque ceiling is J0·A_MAX).
"""

from __future__ import annotations

from twin.massmodel import ASSUMED, gearbox

# A disabled drive's shaft (motor side): a hybrid stepper's detent, period one
# full step (200/turn), reflected to the crank back-driving × N/η. PLACEHOLDER 0
# until measured (the detent gives power back too: to split by its sign then).
DETENT, DETENTS = 0.0, 200
# A disabled drive's gearbox holds (mechanics.md E5, #297): dry friction at the
# crank, MuJoCo's own (dof frictionloss: it holds a static load, sticks and
# slips, Coulomb), on a released drive's crank only (a powered one's losses are
# in the servo fit and η). 12-05 e5-1205b (REAL, host/analysis/e5rec.py): at 10
# poses every released leg stopped after its backlash's step (≤ 4.9°, over in
# 0.3 s) and then crept ≤ 7e-4 °/s; the largest gravity torque a held leg carried
# was 0.3463 N·m (yaw +15°), so the hold is at least that: HOLD 0.35 is that
# bound rounded up (at the bound the plant slips there 0.1 °/s). A lower bound:
# the plant falls where the machine may still hold. HOLD 0 (evals/collapse.py)
# is the free fall, the worst case the contact proxies are verified on.
HOLD = 0.35  # N·m at the crank
# The friction constraint's softness (dof solref, solimp): MuJoCo's default
# (0.02, 0.9–0.95) creeps under a held load at 0.44 °/s; these 2e-4 °/s, the
# machine's 7e-4 (the weld's timeconst, twin/mjcf.py WELD_SOLREF: 2 macro steps).
HOLD_SOLREF, HOLD_SOLIMP = (0.001, 1.0), (0.999, 0.9999, 0.001, 0.5, 2.0)


def drive(rig: dict, j0: float) -> dict:
    """{ratio N, efficiency η^stages, inertia kg·m² at the crank} of one leg's drive."""
    gb = gearbox(rig, ASSUMED.with_(j0=j0))
    return {k: gb[k] for k in ("ratio", "efficiency", "inertia")}
