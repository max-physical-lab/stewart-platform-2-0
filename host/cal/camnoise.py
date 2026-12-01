"""The camera's measured noise, one place for the lanes that use it (the skip rule, host/cal/skiprule.py on Lane A's line, and the leg probe,
host/cal/legmap_pose.py). Measured, not assumed.

SIGMA_STILL_DEG: one still's per-leg crank-angle sd on the 38-still baseline: 0.11–0.16° (host/calrun/skipwatch.py docstring, 2026-11-28); the
upper end is taken. Re-derive it once the camera is calibrated: the calibrated camera changes the still accuracy.
SIGMA_STILL_RAD: the same, in radians."""

from __future__ import annotations

import math

SIGMA_STILL_DEG = 0.16  # deg: one still's per-leg crank-angle sd on the 38-still baseline (the upper end of 0.11–0.16°)
SIGMA_STILL_RAD = math.radians(SIGMA_STILL_DEG)
STILL = math.radians(0.05)  # a leg that moved more than this while it was watched is not at rest: no zero is taken from it
SIGMA_SOURCE = "host/calrun/skipwatch.py docstring: one still's error sd 0.11–0.16° per leg on the 38-still baseline (2026-11-28); upper end"
SIGMA_REDERIVE = "re-measure the per-leg sd once the camera is calibrated (the calibrated camera changes the still accuracy)"
