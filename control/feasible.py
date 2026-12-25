"""The Balance law's crank-feasible limits (#424): how fast its tilt may change so the commanded crank stays within the guard's cap.

The law's state a (2-vector, mm/s²: the ball's acceleration the tilt gives, control/balancer.py) is a pose (control/ctlkernel.py
tilt_pose about the pivot c, plus the base the mode balances about) and, through the host's own IK (Host.ik: the identified legs'
geometry on the real machine, host/session/host.py use_ik; a backlash is the trim's, not the IK's), crank angles q(a). Per leg i,
with w = ȧ (the law's input) and J_i = ∂q_i/∂a,
H_i = ∂²q_i/∂a²,
    q̇_i = J_i·w,    q̈_i = J_i·ẇ + wᵀ·H_i·w.
The law holds |w| ≤ w_cap and |ẇ| ≤ dw (2-norms, on regular ticks, control/balancer.py; ẇ as the guard reads it, its step's Δw over
the guard's Δt), so per leg |q̈_i| ≤ ‖J_i‖·dw + ‖H_i‖₂·w_cap² and |q̇_i| ≤ ‖J_i‖·w_cap: the induced norms, so no direction of w is an exception.
Over the law's whole cone (|a| ≤ a_cap, the cone the plant certifies reachable) that is
    J·w_cap ≤ V,    H·w_cap² + J·dw ≤ A,    J = max_i,a ‖J_i‖,  H = max_i,a ‖H_i‖₂,
V the fastest a balance may turn a crank (host/rules/dynamics.py balance_speed_max: the speed the daemon's filter holds it to), A the room a plan
has (host/safety/accel.py A_PLAN: the cap less the trim's share). The daemon's filter plans under a little less than A (rtcore tag_grid.rs A_G, 4,398 of
4,943 deg/s²): a law that asks for all of A is followed later, never read over the cap. These three (the crank's speed, its acceleration, the cone's reach) are the law's only limits: nothing else caps its
tilt or how fast it moves.

The crank needs more near the cone's edge than near level (J, H grow with the tilt: pingpong 0.0084 → 0.0126 deg per mm/s² from level
to 23°), so the bound is held where the plate is, not at the cone's worst: J and H over each disk |a| ≤ ρ_j give that disk's rate bound
R_j, and the law reads R at its own |a| plus how far the step it is about to take can carry it (rate·h). At level the tilt goes as fast as the
crank's speed lets it, r_0 = V/J_0, and what that leaves of A (its own term H_0·r_0² takes some 5 %) is dw = 2·ω·r_0, which gives the shaper's ω: one number
for the whole cone, since the gain is designed for it. Farther out, R_j solves H_j·R² + 2·ω·J_j·R = A (no more than V/J_j).

2·ω·r is what the shaper's rate changes by on regular ticks; a tick later than 1/ω (32 ms) changes it by up to twice that. No room is kept for that:
the daemon's filter stands between the law and the cranks, and shares each step's acceleration among its axes by the cone's own crank gains,
within A_G (rtcore engine/limits.rs `of_cone`), so a late command costs the plate time, never acceleration. Kept here, that room would halve ω on
every tick for the few that are late.

Sampled, not certified: J_i and H_i on a polar grid of a (RINGS × SPOKES, by central differences of the IK; the outer ring 2h inside
the cap, where tilt_pose's clamp leaves the stencil whole), each maximum raised by
the largest relative change of that quantity between neighbouring grid points (`margin`): how much a maximum between samples can
exceed the sampled one when nothing varies faster than within a cell (the IK is smooth away from a singularity, and Balance's cone
is certified inside the motion space, control/envelope.py). The runtime guard (AccelGuard) still reads every tick.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import overload

import numpy as np

from control.ctlkernel import tilt_poses
from core.units import G_MM

RINGS = 12  # radii of a, 0 … a_cap
SPOKES = 48  # directions of a
H_REL = 1e-3  # the central differences' step, × a_cap (mm/s²)
STENCIL = np.array(
    [(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (1, 1), (1, -1), (-1, 1), (-1, -1)], float
)  # in steps of h


@dataclass(frozen=True)
class CrankLimits:
    omega: float  # rad/s: the shaper's corner, the budget spent whole at level
    rho: np.ndarray  # (RINGS + 1,) mm/s²: the disks' radii, 0 … the cone
    rate: np.ndarray  # (RINGS + 1,) mm/s³: R_j, the bound on |w| anywhere in the disk |a| ≤ rho[j] (non-increasing)
    J: float  # deg per mm/s²: max_i,a ‖∂q_i/∂a‖ over the cone, margin included
    H: float  # deg per (mm/s²)²: max_i,a ‖∂²q_i/∂a²‖₂ over the cone, margin included
    v_peak: float  # deg/s: the fastest crank the law's tilt rate can make (≤ the ceiling)
    budget: float  # deg/s²: A the limits keep to
    margin: float  # the larger of the two margins applied (relative)

    @property
    def w_cap(self) -> float:
        """mm/s³: the rate bound valid in the whole cone (the edge's)."""
        return float(self.rate[-1])

    @property
    def dw(self) -> float:
        """mm/s⁴: the bound on |ẇ| on regular ticks at level, 2·ω·rate[0]."""
        return 2 * self.omega * float(self.rate[0])

    @overload
    def rate_at(self, a_norm: float, h: float) -> float: ...
    @overload
    def rate_at(self, a_norm: np.ndarray, h: float) -> np.ndarray: ...
    def rate_at(self, a_norm: float | np.ndarray, h: float) -> float | np.ndarray:
        """mm/s³: the rate bound for a step of h s from |a| = a_norm: the disk of radius a_norm + rate[0]·h (as far as the step can go),
        read one ring out so that the interpolation is never above a disk that holds it. An array of a_norm reads an array of bounds."""
        out = np.interp(np.asarray(a_norm, float) + float(self.rate[0]) * h, self.rho[:-1], self.rate[1:])
        return float(out) if np.ndim(a_norm) == 0 else out


def crank_limits(ik, base, c, k: float, cone: float, budget: float, v_max: float) -> CrankLimits:
    """The law's limits on the IK `ik` (its `reach`) about pose `base` (6,), pivot c (3,, mm), ball k, the certified cone (deg), within
    the crank acceleration `budget` (deg/s²) and the crank speed `v_max` (deg/s). ValueError where a pose of the cone does not close, or where the
    speed alone takes the whole budget."""

    base, c = np.asarray(base, float), np.ascontiguousarray(c, float)
    a_cap = G_MM / (1 + k) * math.sin(math.radians(cone))
    h = H_REL * a_cap

    # one compiled pass over every pose, not a loop of small calls: this runs at each Balance install in the hub, beside the link's reader,
    # and as ~5,600 Python calls it held the interpreter until the reader starved and the G474 heard nothing (#945, 12-14)
    r = (a_cap - 2 * h) * np.arange(RINGS + 1) / RINGS  # (the stencil stays inside the cap: tilt_pose clamps past it)
    phi = 2 * np.pi * np.arange(SPOKES) / SPOKES
    grid = r[:, None, None] * np.stack([np.cos(phi), np.sin(phi)], axis=1)  # (rings, spokes, 2): a
    a = (grid[:, :, None, :] + h * STENCIL).reshape(-1, 2)
    poses = np.empty((len(a), 6))
    tilt_poses(a, float(k), float(cone), c, poses)
    out, ok = ik.reach_many(base + poses)  # (each leg on its pose-0 branch, as the host's IK)
    if not ok.all():
        x, y = a[int(np.argmin(ok.all(axis=1)))]
        raise ValueError(f"crank_limits: the law's pose at a = ({x:.1f}, {y:.1f}) mm/s² does not close")
    q = np.degrees(out).reshape(RINGS + 1, SPOKES, len(STENCIL), -1)
    q0, qx0, qx1, qy0, qy1, qpp, qpm, qmp, qmm = np.moveaxis(q, 2, 0)
    dx, dy = (qx1 - qx0) / (2 * h), (qy1 - qy0) / (2 * h)
    hxx, hyy = (qx1 - 2 * q0 + qx0) / h**2, (qy1 - 2 * q0 + qy0) / h**2
    hxy = (qpp - qpm - qmp + qmm) / (4 * h**2)
    J = np.hypot(dx, dy).max(axis=2)  # per leg the gradient's 2-norm, the largest leg
    # per leg the symmetric 2×2's spectral norm: |mean| + sqrt(((hxx − hyy)/2)² + hxy²)
    H = (np.abs((hxx + hyy) / 2) + np.sqrt(((hxx - hyy) / 2) ** 2 + hxy**2)).max(axis=2)
    mJ, mH = _margin(J), _margin(H)
    Jd = np.maximum.accumulate(J.max(axis=1)) * (
        1 + mJ
    )  # per disk |a| ≤ r[j]: the largest over its rings (margin included)
    Hd = np.maximum.accumulate(H.max(axis=1)) * (1 + mH)
    j0 = min(1, RINGS)  # (level: the disk out to the first ring)
    r0 = v_max / Jd[j0]
    left = budget - Hd[j0] * r0**2
    if left <= 0:
        raise ValueError(f"crank_limits: a crank at {v_max:g} deg/s takes more than the {budget:g} deg/s² there are")
    omega = left / (2 * Jd[j0] * r0)
    b = 2 * omega * Jd
    rate = np.minimum((-b + np.sqrt(b**2 + 4 * Hd * budget)) / (2 * Hd), v_max / Jd)  # H·R² + 2ωJ·R = A
    rate[0] = rate[j0]  # (a disk of radius 0 is the level pose alone: it reads the first ring's)
    return CrankLimits(
        omega=float(omega),
        rho=r,
        rate=rate,
        J=float(Jd[-1]),
        H=float(Hd[-1]),
        v_peak=float((Jd * rate).max()),
        budget=budget,
        margin=max(mJ, mH),
    )


def _margin(f: np.ndarray) -> float:
    """The largest relative change of f between neighbouring grid points (rings and spokes, the spokes wrapping)."""
    scale = max(float(np.abs(f).max()), 1e-300)
    d = max(float(np.abs(np.diff(f, axis=0)).max()), float(np.abs(f - np.roll(f, 1, axis=1)).max()))
    return d / scale
