"""The Balance law's crank-feasible limits (#424): how fast its tilt may change so the commanded crank stays within the guard's cap.

The law's state a (2-vector, mm/s²: the ball's acceleration the tilt gives, control/balancer.py) is a pose (control/ctlkernel.py
tilt_pose about the pivot c, plus the base the mode balances about) and, through the host's own IK (Host.ik: the identified legs'
geometry on the real machine, host/session/host.py use_ik; a backlash is the trim's, not the IK's), crank angles q(a). Per leg i,
with w = ȧ (the law's input) and J_i = ∂q_i/∂a,
H_i = ∂²q_i/∂a²,
    q̇_i = J_i·w,    q̈_i = J_i·ẇ + wᵀ·H_i·w.
The law holds |w| ≤ w_cap and |ẇ| ≤ dw (2-norms, control/balancer.py; ẇ as the guard reads it, its step's Δw over the guard's
Δt), so per leg |q̈_i| ≤ ‖J_i‖·dw + ‖H_i‖₂·w_cap² and |q̇_i| ≤ ‖J_i‖·w_cap: the induced norms, so no direction of w is an exception.
Over the law's whole cone (|a| ≤ a_cap) that is
    dw_crank = (A − H·w_cap²) / J,    J = max_i,a ‖J_i‖,  H = max_i,a ‖H_i‖₂,
A the room a plan has (host/safety/accel.py A_PLAN: the cap less the trim's share).

Sampled, not certified: J_i and H_i on a polar grid of a (RINGS × SPOKES, by central differences of the IK; the outer ring 2h inside
the cap, where tilt_pose's clamp leaves the stencil whole), each maximum raised by
the largest relative change of that quantity between neighbouring grid points (`margin`): how much a maximum between samples can
exceed the sampled one when nothing varies faster than within a cell (the IK is smooth away from a singularity, and Balance's cone
is certified inside the motion space, control/envelope.py). The runtime guard (AccelGuard) still reads every tick.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from control.ctlkernel import tilt_poses
from core.units import G_MM

RINGS = 12  # radii of a, 0 … a_cap
SPOKES = 48  # directions of a
H_REL = 1e-3  # the central differences' step, × a_cap (mm/s²)
STENCIL = np.array([(0, 0), (-1, 0), (1, 0), (0, -1), (0, 1), (1, 1), (1, -1), (-1, 1), (-1, -1)], float)  # in steps of h


@dataclass(frozen=True)
class CrankLimits:
    dw: float  # mm/s⁴: the bound on |ẇ| that keeps the crank within the budget everywhere in the cone (dw_crank)
    J: float  # deg per mm/s²: max_i,a ‖∂q_i/∂a‖, margin included
    H: float  # deg per (mm/s²)²: max_i,a ‖∂²q_i/∂a²‖₂, margin included
    v_peak: float  # deg/s: J·w_cap, the fastest crank the law's tilt rate can make
    budget: float  # deg/s²: A the limits keep to
    margin: float  # the larger of the two margins applied (relative)


def crank_limits(ik, base, c, k: float, tilt_max: float, w_cap: float, budget: float, v_max: float) -> CrankLimits:
    """The law's limits on the IK `ik` (its `reach`) about pose `base` (6,), pivot c (3,, mm), ball k, tilt cap tilt_max (deg),
    the law's tilt-rate cap w_cap (mm/s³), within the crank acceleration `budget` (deg/s²) and speed `v_max` (deg/s).
    ValueError where a pose of the cone does not close, the speed ceiling is passed, or the tilt rate alone spends the budget."""

    base, c = np.asarray(base, float), np.ascontiguousarray(c, float)
    a_cap = G_MM / (1 + k) * math.sin(math.radians(tilt_max))
    h = H_REL * a_cap

    # one compiled pass over every pose, not a loop of small calls: this runs at each Balance install in the hub, beside the link's reader,
    # and as ~5,600 Python calls it held the interpreter until the reader starved and the G474 heard nothing (#945, 12-14)
    r = (a_cap - 2 * h) * np.arange(RINGS + 1) / RINGS  # (the stencil stays inside the cap: tilt_pose clamps past it)
    phi = 2 * np.pi * np.arange(SPOKES) / SPOKES
    grid = r[:, None, None] * np.stack([np.cos(phi), np.sin(phi)], axis=1)  # (rings, spokes, 2): a
    a = (grid[:, :, None, :] + h * STENCIL).reshape(-1, 2)
    poses = np.empty((len(a), 6))
    tilt_poses(a, float(k), float(tilt_max), c, poses)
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
    Jm, Hm = J.max() * (1 + mJ), H.max() * (1 + mH)
    v_peak = Jm * w_cap
    if v_peak > v_max:
        raise ValueError(f"crank_limits: the law's tilt rate makes the crank {v_peak:.0f} deg/s > its ceiling {v_max:.0f}")
    room = budget - Hm * w_cap**2
    if not room > 0:
        raise ValueError(f"crank_limits: the tilt rate alone needs {Hm * w_cap**2:.0f} deg/s² of the crank's {budget:.0f}")
    return CrankLimits(dw=room / Jm, J=Jm, H=Hm, v_peak=v_peak, budget=budget, margin=max(mJ, mH))


def _margin(f: np.ndarray) -> float:
    """The largest relative change of f between neighbouring grid points (rings and spokes, the spokes wrapping)."""
    scale = max(float(np.abs(f).max()), 1e-300)
    d = max(float(np.abs(np.diff(f, axis=0)).max()), float(np.abs(f - np.roll(f, 1, axis=1)).max()))
    return d / scale
