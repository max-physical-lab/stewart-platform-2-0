"""The IMU tilt watch: detect only (the calibration rewrite, phase 1).

Each look compares the plate IMU's gravity with the vertical the FK of the encoder reads gives (the tilt residual, deg). A residual over the
threshold is a hold over; CONFIRM_HOLDS in a row is a doubt. The watch never gates or drives: the machine's zeros state (host/rules/zeros.py)
is what it feeds. A look where the reads close no pose says nothing about gravity: it is `unclosed`, and it neither counts as clean nor resets.

The threshold is not chosen here. It is measured (the healthy residual's tail, the residual at known slips, the smallest tilt a single-leg
whole turn produces), and it is passed in; an unset threshold makes the watch refuse to judge."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

OK = "ok"
SUSPECT = "suspect"  # over the threshold, not yet confirmed
DOUBT = "doubt"  # CONFIRM_HOLDS holds over the threshold in a row
UNCLOSED = "unclosed"  # the reads close no pose: no judgement about gravity

CONFIRM_HOLDS = 3  # holds in a row over the threshold that make a doubt (the slip sentinel's K, kept)


@dataclass(frozen=True)
class Watch:
    threshold_deg: float | None
    streak: int = 0


def step(w: Watch, residual_deg: float) -> tuple[Watch, str]:
    """One look's residual (deg; inf: the reads close no pose) -> (the watch after it, its status)."""
    if w.threshold_deg is None:
        raise ValueError("the tilt watch has no threshold: the measured table sets it before it judges")
    if math.isinf(residual_deg):
        return w, UNCLOSED
    streak = w.streak + 1 if residual_deg > w.threshold_deg else 0
    status = DOUBT if streak >= CONFIRM_HOLDS else SUSPECT if streak else OK
    return replace(w, streak=streak), status
