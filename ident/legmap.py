"""Which leg a CAN address drives, and which way +q turns it: the detector (the mapping itself is the user's call,
docs/bringup.md §1 — this reports what the plate did, the user confirms it against the wiring).

One drive at a time moved by a small step (a few degrees of crank) while the others hold; the marker camera sees the
plate's pose change Δ (ident/marker.py pose_from_pixels). The model says leg i's +q moves the plate by the i-th column
of the pose Jacobian (balance/kin.py CrankIK.jacobian inverted) times the step: the best signed match over the six legs
is the leg, and its sign the direction. `confusable` is the smallest angle between two legs' columns (rows scaled
so mm and deg count alike): if it is small the step is too small for the camera to tell them apart."""

from __future__ import annotations

import numpy as np

from balance.kin import CrankIK

SCALE = np.array([1.0, 1.0, 1.0, 5.0, 5.0, 5.0])  # 1 deg of tilt counts as 5 mm: a plate-edge lever


def columns(ik: CrankIK, pose) -> np.ndarray:
    """(6 pose rows, 6 legs): the plate's motion for +1 rad of each crank, scaled."""
    return (SCALE[:, None] * np.linalg.inv(ik.jacobian(np.asarray(pose, float)))).T.T


def match(ik: CrankIK, pose, delta) -> dict:
    """The leg and sign whose column best explains the plate's pose change `delta` (mm, deg)."""
    cols = columns(ik, pose)
    d = SCALE * np.asarray(delta, float)
    unit = cols / np.linalg.norm(cols, axis=0)
    cos = unit.T @ d / np.linalg.norm(d)
    leg = int(np.argmax(np.abs(cos)))
    runner_up = float(np.sort(np.abs(cos))[-2])
    return {"leg": leg, "sign": int(np.sign(cos[leg])), "cos": float(abs(cos[leg])), "runner_up": runner_up}


def confusable(ik: CrankIK, pose) -> float:
    """Smallest angle (deg) between two legs' columns, either sign."""
    cols = columns(ik, pose)
    unit = cols / np.linalg.norm(cols, axis=0)
    g = np.abs(unit.T @ unit - np.eye(6))
    return float(np.degrees(np.arccos(g.max())))
