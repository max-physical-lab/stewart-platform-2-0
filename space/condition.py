"""The machine's conditioning margin (docs/impulse-singularity.md §6).

The six rods are two-force members: the plate holds a wrench only through
their lines, so σ_min of Ã = [u_i, (p_i − c) × u_i / L] (the retired singularity tool's,
rod lines u_i, upper joints p_i, the platform center c, L 100 mm) → 0 at a
type-2 singularity, where the drives' stiffness along the gap direction
vanishes: at σ 0.077 the plant sags 7.8 mm under its own weight from < 1 mrad
of crank error and its lowest mode drops from 40 to 10 Hz. The machine's
space (the one with the operating error, space/kinematic.py) keeps σ_min ≥
COND over its whole error ball: the pose's own σ must clear COND + FALL, FALL
the most σ falls over the ball (sampled: over 11,728 poses with σ 0.15–0.6,
its 27 states fell at most 0.056 below the pose's near the margin (σ 0.25–0.35),
0.072 anywhere; FALL 0.08, scaled with the ball's size e). A bound on the
pose's own σ, not the ball's sampled states: those are fixed in world axes,
so their minimum is not invariant under the machine's symmetries (a pose and
its 120° image disagreed, tests/test_space_symmetry.py); σ is. A performance
margin, not a clearance. COND 0.25 ≈ a linear gravity sag ≤ 0.5 mm; it cuts
~11.5 % of the volume, at the edges. Measured on 2026-10-20's space before
adopting it: the task box (±25 mm, ±15°, yaw ±20°) about zero and about
home, home's Balance cones and Return's strike sheets all stay ≥ 0.38."""

from __future__ import annotations

import numpy as np

COND = 0.25  # σ_min(Ã) the machine's space keeps over the error ball
FALL = 0.08  # the most σ falls over the operating error's ball (e 1.5 mm; scaled with e)
E_FALL = 1.5  # mm: the ball FALL was measured on (space/error.py ERR)
L = 100.0  # mm: the wrench's characteristic length (as the retired singularity and coverage tools used it)


def sigma(P, q, Tp, bodies=None) -> np.ndarray:
    """σ_min(Ã) per state: joint vectors q (…×6×6) and the plate's (R …×3×3, t …×3) (a Report's, a Ball's);
    bodies: their forward kinematics if known (a Report's)."""
    R, t = P.legs.forward(q) if bodies is None else bodies
    lower = np.einsum("...lij,lj->...li", R[..., 0, :, :], P.legs.lower) + t[..., 0, :]
    upper = np.einsum("...lij,lj->...li", R[..., 2, :, :], P.legs.upper) + t[..., 2, :]
    d = upper - lower
    u = d / np.linalg.norm(d, axis=-1, keepdims=True)
    c = np.einsum("...ij,j->...i", np.asarray(Tp[0]), P.center) + np.asarray(Tp[1])
    A = np.concatenate([u, np.cross(upper - c[..., None, :], u) / L], -1)
    return np.linalg.svd(A, compute_uv=False)[..., -1]


def first(P, r, err: dict) -> dict | None:
    """The condition stop at a solved pose r (with the operating error err), or None."""
    s = float(sigma(P, r.q, r.Tp, r.bodies))
    need = COND + FALL * err["e"] / E_FALL
    if s >= need:
        return None
    return {"type": "condition", "sigma": s, "cond": COND, "need": need, "within": err["e"]}
