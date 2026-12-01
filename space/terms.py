"""The terms a sweep's product (joint_limits.json) depends on beyond the geometry its signatures hash (source/provenance.py TERMS).
Pure: the freshness judge reads them without loading the collision library. space/collide.py and space/limits.py take their constants
from here."""

from twin.tessellation import SLACK_MAX

CLEAR = 1.5  # mm: least clearance between parts that do not touch by design (deliberate gaps are 2 mm)
SLACK = 2 * SLACK_MAX  # mm: each collision triangle lies within SLACK_MAX of its true surface (measured against a
# finer tessellation, the build refuses a part past it: twin/deflection.py), so a clearance on the meshes is decided at
# margin + SLACK (check, probe): CLEAR holds between the true surfaces. A pair is decided at margin + its two
# parts' measured slack (Collider.pslack, at most SLACK; SLACK_RULE). Self pairs (same leg, designed contact)
# ignore the margin: a pad there would read the mated faces as a hit.
SLACK_RULE = 2  # how a pair's slack is set (2: its parts' measured; 1: SLACK each), signed (space/limits.py slacked)
ZONE = {"radial": 14.0, "axial": 55.0}  # mm: 608 bearing seat r 11.05 + margin; yoke bearings 48 mm off center
STEP, TOL = 2.0, 0.05  # deg: coarse march, then bisection to TOL


def limits_terms() -> dict:  # what a sweep reads beyond the geometry its signatures hash (source/provenance.py TERMS)
    return {"zone": dict(ZONE), "slack": SLACK, "rule": SLACK_RULE, "clear": CLEAR, "step": STEP, "tol": TOL}
