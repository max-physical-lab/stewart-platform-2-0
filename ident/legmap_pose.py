"""Leg mapping from one pose move (the platform rig, where there is no per-leg move): the G474 maps each configured index to a physical
crank through its CONFIG legmap. Command one pose, measure the physical plate pose by camera, and match each index's commanded crank
change to the physical crank change that the camera's pose implies (a permutation: Hungarian on |dq_cmd − dq_obs|).

- `probe_pose` (offline, deterministic): a pose offset from home whose six IK crank changes are pairwise further apart than MARGIN_SIGMA
  camera-crank sigmas, so the assignment is identifiable; kept well inside the workspace (the IK must close, and a 4 mm / 3° bound).
- `assign`: the permutation of the least total |dq_cmd_i − dq_obs_j|, with the best and second-best (a transposition of the best) gap as
  its margin; a margin under MARGIN_MIN is a refusal, not a guess.

Pure: the IK (balance/kin.py CrankIK) and the arrays. The recorder and the camera's pose are host/calrecord.py and ident/step_homing.py."""

from __future__ import annotations

import itertools

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import camnoise

SIGMA_RAD = camnoise.SIGMA_STILL_RAD  # the measured one still's crank sd (ident/camnoise.py): 0.16°
MARGIN_SIGMA = 6.0  # the probe's crank changes are this many camera-crank sigmas apart at least
MARGIN_MIN = 2.0  # cost units (sum of |dq| errors / sigma): below this the best and second-best matches are not separated
PROBE_OFFSETS = np.array([  # pose offsets (mm, deg) from home, tried in order. Searched offline over combined offsets (heave, both lateral
    # shifts, the three tilts and yaw) inside 4 mm and 3°: the first gives the six crank changes a minimum pairwise gap of 2.03° at the
    # measured sigma (12.7 σ, the requirement being 6 σ = 0.96°): a 2× margin. The yaw-free offsets of a pure heave and y-tilt do not
    # separate mirror-symmetric legs; the x-shift and the x-tilt do. (The search script is not kept: the value is pinned by the test.)
    [0.0, -4.0, -2.0, 3.0, 0.0, 0.0],
    [0.0, 4.0, -2.0, -3.0, 0.0, 0.0],
])


def dq_of(ik, pose, home) -> np.ndarray:
    """(6,) rad: each index's crank change from `home` to `pose` (the IK's cranks, the host's coordinate)."""
    q0 = ik.solve(np.asarray(home, float), np.zeros(6))
    return ik.solve(np.asarray(pose, float), q0) - q0


def probe_pose(ik, home, sigma_rad: float) -> np.ndarray:
    """The first probe offset (PROBE_OFFSETS order) whose six crank changes are pairwise separated by MARGIN_SIGMA·sigma and whose IK
    closes. ValueError if none does: the rig's probe is then a per-leg move, not a pose."""
    home = np.asarray(home, float)
    for off in PROBE_OFFSETS:
        try:
            dq = dq_of(ik, home + off, home)
        except (ValueError, RuntimeError):
            continue
        gaps = np.abs(dq[:, None] - dq[None, :])[np.triu_indices(6, 1)]
        if gaps.min() > MARGIN_SIGMA * sigma_rad:
            return home + off
    raise ValueError(f"no probe pose separates the six crank changes by {MARGIN_SIGMA:g} sigma ({sigma_rad:.2e} rad)")


def assign(dq_cmd, dq_obs, sigma_rad: float) -> tuple[np.ndarray, float]:
    """(perm, margin): perm[i] = the physical crank j (of dq_obs) that index i's commanded change dq_cmd[i] matches; margin = the cost gap
    between the best permutation and the best one that is not it (a transposition of two indices). ValueError under MARGIN_MIN."""
    c = np.abs(np.asarray(dq_cmd, float)[:, None] - np.asarray(dq_obs, float)[None, :]) / sigma_rad
    rows, cols = linear_sum_assignment(c)
    best = float(c[rows, cols].sum())
    perm = cols.copy()
    second = np.inf
    for i, j in itertools.combinations(range(6), 2):
        alt = perm.copy()
        alt[i], alt[j] = alt[j], alt[i]
        second = min(second, float(c[np.arange(6), alt].sum()))
    margin = second - best
    if margin < MARGIN_MIN:
        raise ValueError(f"leg mapping not separated: best and second-best assignments differ by {margin:.2f} (want ≥ {MARGIN_MIN:g}); "
                         "the probe pose or the camera's crank measurement is not good enough to say")
    return perm, margin
