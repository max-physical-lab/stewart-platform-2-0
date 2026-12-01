"""Which motor turn each crank is on after power-up (docs/bringup.md §1): the integer part of the homing.

A 42D's encoder is one motor turn absolute (0x35 mod 16384), the crank is 1/N of it: the crank angle is known mod
one turn (host/link/calmodel.py TURN) = 2π/N = 22.5°, and the turn count k is the unknown (task box −34…+35° = 4 candidates a leg; full space −140…+85°).
The continuous part (the encoder zero error z, host/cal/homing.py) is a constant once measured, so only k needs finding at
a boot, and it needs only a COARSE reference: any estimate of the cranks good to a fraction of TURN. Here the reference
is the plate's pose from the camera's markers (host/sense/marker.py): pose → IK → crank, rounded to the encoders' residue.
`margin` is how far from a whole turn each leg's estimate fell (0 = exact; ≥ 0.25 = ambiguous). Refusing to boot on it is the
caller's duty; no boot path calls `turn_counts` yet (docs/bringup.md option C is designed, not wired).
"""

from __future__ import annotations

import numpy as np

from kin.crank import CrankIK

from host.sense.marker import pose_from_pixels

AMBIGUOUS = 0.25  # of a turn: a leg's estimate this far from a whole turn is not trusted


def turn_counts(ik: CrankIK, ratio: float, q_mod, pose) -> tuple[np.ndarray, np.ndarray]:
    """(k (6,) int, margin (6,) turns). q_mod: each crank's encoder residue in [0, TURN) rad (the host's coordinate, so
    that the host's crank = q_mod + k·TURN); pose: the plate pose (mm, deg) seen by the camera."""
    turn = 2 * np.pi / ratio
    q = ik.solve(np.asarray(pose, float), np.zeros(ik.n))
    f = (q - np.asarray(q_mod, float)) / turn
    k = np.round(f)
    return k.astype(int), np.abs(f - k)


def from_markers(ik: CrankIK, ratio: float, q_mod, px, cam, local, guess) -> tuple[np.ndarray, np.ndarray]:
    """As `turn_counts`, the pose read off the marker pixels `px` (from the guess pose, e.g. the landing pose)."""
    pose, _ = pose_from_pixels(px, cam, local, guess)
    return turn_counts(ik, ratio, q_mod, pose)
