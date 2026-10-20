"""The machine's conditioning margin (docs/impulse-singularity.md §6).

The six rods are two-force members: the plate holds a wrench only through
their lines, so σ_min of Ã = [u_i, (p_i − c) × u_i / L] (mech/singular.py's,
rod lines u_i, upper joints p_i, the platform center c, L 100 mm) → 0 at a
type-2 singularity, where the drives' stiffness along the gap direction
vanishes: at σ 0.077 the plant sags 7.8 mm under its own weight from < 1 mrad
of crank error and its lowest mode drops from 40 to 10 Hz. The machine's
space (the one with the operating error, space/kinematic.py) keeps σ_min ≥
COND at the pose and at every state of its error ball (the 27 states
space/error.py solves: sampled, not proven — a performance margin, not a
clearance; read only when the pose's own σ is within CUSHION of COND: over
2291 poses spanning the extents the states fall at most 0.049 below the
pose's, so the 27 states (145 µs) are skipped for most poses). COND 0.25 ≈
a linear gravity sag ≤ 0.5 mm; it cuts ~11.5 % of the volume, at the edges. Measured on 2026-10-20's space before adopting it:
the task box (±25 mm, ±15°, yaw ±20°) about zero and about home, home's
Balance cones and Return's strike sheets all stay ≥ 0.38."""

from __future__ import annotations

import numpy as np

COND = 0.25  # σ_min(Ã) the machine's space keeps
CUSHION = 0.15  # the ball's states read below COND + this (3× the largest fall measured over the ball)
L = 100.0  # mm: the wrench's characteristic length (mech/singular.py L, design/coverage.py's)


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


def first(P, r, ball, err: dict) -> dict | None:
    """The condition stop at a solved pose r and its error ball's states, or None."""
    s = float(sigma(P, r.q, r.Tp, r.bodies))
    within = None
    if COND <= s < COND + CUSHION:
        s, within = float(sigma(P, ball.q, ball.Tp).min()), err["e"]
    if s >= COND:
        return None
    return {"type": "condition", "sigma": s, "cond": COND, **({"within": within} if within else {})}
