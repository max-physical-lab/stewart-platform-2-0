"""The error ball's second-order model (space/error.py, space/nbgeom.py): a
quantity read at NS states of the ball around a pose — the pose (index 0),
its twelve extremes (±e along x y z, ±e/ρ about them; + then −), then the
fifteen two-axis mixes (axes PA, PB at MIX each, on the ball's boundary) —
gives its slopes and its whole curvature, so its change over the ball is
bounded to second order (curve), and past it (rest) by how fast its
sources' series shrink (ratio: the joints it is read through, space/error.py
ratios). The first-order bound
(slopes from the extremes alone) missed where joints swing degrees within
the error: a point's arc leaves its tangent by r·φ²/2, between the axes;
the second order alone, near a singularity (the crank and the rod in line,
the gimbal's Rr and R3 in line), where a joint swings 10–40° within 1.5 mm:
there the series barely shrinks (FORM, FORM_REACH: calibrated by
space/calibrate.py on the ball sampled along two spaces' certified paths
and 1.5× past their ends, 8866 poses).
"""

from __future__ import annotations

import math

import numpy as np

from .ik import njit


@njit(inline="always")
def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


PA = np.array([a for a in range(6) for b in range(a + 1, 6)])  # the mixes' axes (x y z, then the turns)
PB = np.array([b for a in range(6) for b in range(a + 1, 6)])
MIX = np.array([2 ** -0.5 if (a < 3) == (b < 3) else 0.5 for a, b in zip(PA, PB)])  # on the ball's boundary
NS = 13 + len(PA)
FORM = (4.2, 7.2)  # rest's (kappa, lam): 3× every sampled excess of a joint's swing, a body's corner, a pair's (4.19, 7.17)
FORM_REACH = (2.4, 5.8)  # the same for the reach residuals (2.34, 5.77; smooth in their sources: no joint solved from them)
FLOOR = 1e-9  # a curvature share below this is rounding (rad, mm)
W = np.vstack([np.zeros(6), np.eye(6), -np.eye(6), np.zeros((len(PA), 6))])  # each state's place in the ball
W[13 + np.arange(len(PA)), PA] = W[13 + np.arange(len(PA)), PB] = MIX  # (units of e and e/ρ)


@njit()
def sigma(g, lo):
    """Largest singular value of the 3×3 matrix with columns g[lo], g[lo+1],
    g[lo+2] (the largest eigenvalue of its Gram matrix, trigonometric cubic)."""
    c0, c1, c2 = g[lo], g[lo + 1], g[lo + 2]
    a, b, d = _dot(c0, c0), _dot(c1, c1), _dot(c2, c2)
    x, y, z = _dot(c0, c1), _dot(c1, c2), _dot(c0, c2)
    p1 = x * x + y * y + z * z
    if p1 < 1e-30:
        return math.sqrt(max(a, b, d))
    q = (a + b + d) / 3
    p = math.sqrt(((a - q) ** 2 + (b - q) ** 2 + (d - q) ** 2 + 2 * p1) / 6)
    B0, B1, B2, B4, B5, B8 = (a - q) / p, x / p, z / p, (b - q) / p, y / p, (d - q) / p
    det = B0 * (B4 * B8 - B5 * B5) - B1 * (B1 * B8 - B5 * B2) + B2 * (B1 * B5 - B4 * B2)
    phi = math.acos(max(-1.0, min(1.0, det / 2))) / 3
    return math.sqrt(max(0.0, q + 2 * p * math.cos(phi)))


@njit(inline="always")
def ratio(lin, quad):
    """How fast a quantity's series over the ball shrinks: r = quad / (lin / 2),
    the second term over the first; a cone (no slope, all curvature) -> inf;
    a curvature under FLOOR (rounding) -> 0. An estimate: a source whose
    third order outweighs its second (odd, e.g. acos near the crank's dead
    center) reads low — there the reach residuals (space/reach.py) stop it."""
    return 0.0 if quad <= FLOOR else 2 * quad / lin if lin > 0 else math.inf


@njit(inline="always")
def rest(lin, quad, r, form):
    """All but the slope of a quantity's change over the ball whose sources
    (the joints it is read through: space/error.py ratios) shrink by r per
    order: its curvature's share quad, then the terms past it — at least a
    geometric series from the third, G = (lin·r/2 + quad)·r/(1 − r) (the
    slope carried through the sources' curvature, and the quantity's own),
    times the fitted tent min(2·kappa·r, lam·(1 − r)) where it is larger
    (form = (kappa, lam)). The sampled excess past G peaks near r = 1/2: a
    √-type source (the crank's acos near its dead center, a PK2 near its
    discriminant's root) shrinks at twice its estimate, so its root enters
    the ball (the IK leaves it) as r reaches 1/2; past it only sources whose
    estimate holds, which G alone covers with room (at r 0.8 a sample uses
    13% of it). r ≥ 1 (a singularity within the ball) -> inf."""
    if r >= 1:
        return math.inf
    return quad + (lin * r / 2 + quad) * r / (1 - r) * max(1.0, min(2 * form[0] * r, form[1] * (1 - r)))


@njit(inline="always")
def curve(x, g, h):
    """A quantity's values x at the NS states -> (its slope over the ball, its
    curvature's share): over the ball it differs from x[0] by at most their
    sum to second order. The ball is {|u| + |v| ≤ 1} in units of e and
    e/ρ (u the translation, v the turn), so the slopes g (central, ±) give at
    most the larger of |g_u| and |g_v|, and the curvature H (diagonal from ±,
    the rest from the mixes) at most half the largest Frobenius norm of its
    blocks H_uu, H_vv, H_uv (λ² + 2λμ + μ² ≤ 1). g, h: scratch 6."""
    su, sv, huu, hvv, huv = 0.0, 0.0, 0.0, 0.0, 0.0
    for a in range(6):
        g[a], h[a] = (x[1 + a] - x[7 + a]) / 2, x[1 + a] + x[7 + a] - 2 * x[0]
        if a < 3:
            su, huu = su + g[a] * g[a], huu + h[a] * h[a]
        else:
            sv, hvv = sv + g[a] * g[a], hvv + h[a] * h[a]
    for n in range(len(PA)):
        a, b, m = PA[n], PB[n], MIX[n]
        c = (x[13 + n] - x[0] - m * (g[a] + g[b])) / (m * m) - (h[a] + h[b]) / 2
        if b < 3:
            huu += 2 * c * c
        elif a >= 3:
            hvv += 2 * c * c
        else:
            huv += c * c
    return math.sqrt(max(su, sv)), math.sqrt(max(huu, hvv, huv)) / 2


@njit(inline="always")
def fall(x, g, h, r, form):
    """curve, past second order at r -> (slope, rest): over the whole ball the
    quantity differs from x[0] by at most their sum."""
    lin, quad = curve(x, g, h)
    return lin, rest(lin, quad, r, form)


@njit()
def fall3(f, g, h, r):
    """fall for a 3-vector's values f (NS×3) -> (σ of its slopes over the
    translation half, over the rotation half, the rest); g, h scratch 6×3."""
    a, b, quad = curve3(f, g, h)
    return a, b, rest(max(a, b), quad, r, FORM)


@njit()
def curve3(f, g, h):
    """curve for a 3-vector's values f (NS×3) -> (σ of its slopes over the
    translation half, over the rotation half, its curvature's share)."""
    huu, hvv, huv = 0.0, 0.0, 0.0
    for a in range(6):
        for k in range(3):
            g[a, k], h[a, k] = (f[1 + a, k] - f[7 + a, k]) / 2, f[1 + a, k] + f[7 + a, k] - 2 * f[0, k]
            if a < 3:
                huu += h[a, k] * h[a, k]
            else:
                hvv += h[a, k] * h[a, k]
    for n in range(len(PA)):
        a, b, m = PA[n], PB[n], MIX[n]
        for k in range(3):
            c = (f[13 + n, k] - f[0, k] - m * (g[a, k] + g[b, k])) / (m * m) - (h[a, k] + h[b, k]) / 2
            if b < 3:
                huu += 2 * c * c
            elif a >= 3:
                hvv += 2 * c * c
            else:
                huv += c * c
    return sigma(g, 0), sigma(g, 3), math.sqrt(max(huu, hvv, huv)) / 2


@njit()
def curves(X, out):
    """Per column of X (NS×M) -> out M×3 (filled): its slope, curvature's share, ratio."""
    g, h, x = np.empty(6), np.empty(6), np.empty(NS)
    for j in range(X.shape[1]):
        for s in range(NS):
            x[s] = X[s, j]
        out[j, 0], out[j, 1] = curve(x, g, h)
        out[j, 2] = ratio(out[j, 0], out[j, 1])


@njit()
def falls(X, r, form, out):
    """fall's sum per column of X (NS×M) at ratios r (M) -> out M (filled)."""
    g, h, x = np.empty(6), np.empty(6), np.empty(NS)
    for j in range(X.shape[1]):
        for s in range(NS):
            x[s] = X[s, j]
        a, b = fall(x, g, h, r[j], form)
        out[j] = a + b
