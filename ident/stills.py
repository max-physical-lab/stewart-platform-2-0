"""The two stills of the vision zero (host/camera/visionzero.py) as the sim's camera gives them, and the zero they give: the sim's stand-in for
the real camera (docs/bringup.md §2). No step or record code here, so ident/record.py and ident/step_zero.py both read it without a cycle."""

from __future__ import annotations

import numpy as np

from host.cal import calibrate as C
from host.cal.camnoise import SIGMA_STILL_RAD

N_STILLS = 2  # visionzero's two stills


def still_errors(w) -> np.ndarray:
    """(2, 6) deg: the two stills the sim's camera gives of the machine `w` before any re-zero (its hidden zero error plus one still's noise)."""
    return np.degrees(w.zero + np.random.default_rng(w.seed + 7919).normal(0.0, SIGMA_STILL_RAD, (N_STILLS, 6)))


def cal_of(e_deg: np.ndarray) -> C.Cal:
    """The zero the stills give (their mean, rad) and its covariance (one still's sd over the number of stills)."""
    return C.Cal(np.radians(e_deg.mean(axis=0)), np.eye(6) * SIGMA_STILL_RAD**2 / len(e_deg), len(e_deg))
