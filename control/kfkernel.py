"""The steps of the ball's filter, compiled; the model they stand for is control/estimator.py's. No call here is answered by the platform's math
library (`math.sqrt` is IEEE's), so their results are the same bits on every platform (tests/test_kfkernel.py).

    x (21,)          the ball: place 0:2, speed 2:4, pull 4:6, level 6:8, drag 8, gain 9, slope of the pull 10:13 (xx, xy, yy), sighting error
                     13:15 and its slope along the way rolled 15:18 (xx, xy, yy), heavy 18:21 (the ball's own pull, turning with it)
    P (21, 21)       its covariance
    m (14,)          what else is known of it: LIES, AT (2), NOISE, COUNT, SINCE, MISS, ODD, ODDS (2 × 3)
    Z (FRAMES, 10)   its last frames, a ring: (t, x, y); the odd ones are not among them; and level, drag, gain and heavy as they were told before each
    s                the spec's numbers by name, and radius_mm the last sighting's radius
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

N = 21
# m: 1 while it lies; where it does, or did last (mm); the frames' noise (mm²); how many; since when it lies; what the frames miss its forecast by, as a
# share of the variance that is expected of it; how many odd ones came in a row (2 at most), and the last two of them: (t, x, y) each, the older first
LIES, AT, NOISE, COUNT, SINCE, MISS, ODD, ODDS, M = 0, 1, 3, 4, 5, 6, 7, 8, 14
NOWHERE = 1e6  # mm, for a ball that did not lie yet
FRAMES = 64  # kept: CREEP_S of them at 200 a second

SLOW = 8.0  # mm/s: the speed about which the drag turns round with the ball
HEAVY_STEP = 0.1  # rad: the largest turn of the heavy vector done in one piece (`_heavy_ab`'s polynomials are exact to the last bit there)
# mm/s² and a share: no ball rolls worse, none feels a tilt more differently from the one the host takes it for
DRAG_MAX, GAIN_MAX = 1000.0, 0.3
# mm/s²: no place pulls a ball farther than this off the plate's level: what seems to is a hand that holds the ball, or carries it (`_not_its_own`). A deep
# pit and a heavy side together do too, up to 7 times in 20 s; at 1050 none does, but a ball that a hand carries off and lets go runs 60 mm past its target
HAND_PULL = 700.0
# `uneven_found`: the way (mm) over which it is found; the share of the filter's own error taken out of what it finds (all of it makes a tennis ball smooth,
# 48-79 mm/s² of its 167, and none makes a smooth ball rough, 190); × what is found, and no less than (mm/s²), what a place is taken for: a ball pulls hardest
# in its few steep pits, which a frame shows late
UNEVEN_WAY, UNEVEN_OWN, UNEVEN_BY, UNEVEN_MIN = 60.0, 0.5, 2.0, 100.0
LEVEL_WALK, DRAG_WALK = 20.0, 10.0  # mm/s² per √s

NOISE_GAP = 0.06  # s: four frames within this long tell the noise; over a gap they do not
HALF = math.log(2.0)  # × σ²: the mean square over the two axes that half of the frames of a Gaussian noise are within

ODD_SD = 5.0  # σ: a frame this far from where the ball should be did not see it there
BESIDE = 15.0  # mm: a frame no farther off than this, less than the smallest ball's radius, may have seen the ball
MISS_MIN = 0.01  # the least that MISS is taken for: 0.04 mm of 0.36, a camera's best

STILL_S, STILL_V = 0.1, 8.0  # s, mm/s: a ball whose frames of so long show no more speed than this lies
FAINT = 50.0  # mm/s²: a ball with less drag than this is held by nothing: it shows no speed only while it turns round
# mm/s: one whose drag may still turn out to be less lies once its frames show less than this for twice as long
UNSURE_V = 3.0
STOPS_V = 25.0  # mm/s: a ball that the filter has faster than this does not lie
SAYS = 0.8  # × the drag: a ball that comes to lie says that nothing pulls it, to within this
# mm, s: a ball that lay rolls once a frame (4σ at least), and the line through the frames of so long, are off its place
OFF_MM, OFF_S = 0.8, 0.05
CREEP_S, CREEP_V = 0.25, 3.0  # s, mm/s: or once the frames of so long show that it creeps
CREEP_SAYS = 0.4  # × the drag: what pulls a ball that creeps is its drag, to within this
SAYS_MIN = 5.0  # mm/s²: and neither says more than this


@numba.njit(cache=True)
def ahead(x, a0, a1, dt, s):
    """x of a ball that rolls, dt s on under the tilt's pull a. Implicit in what damps (the drag, and the way over which a place's pull is forgotten), so a
    late tick or a fast ball, which make a long step, do not set it swinging."""
    vx, vy = x[2], x[3]
    speed2 = vx * vx + vy * vy
    slows = 1 + x[8] * dt / math.sqrt(speed2 + SLOW * SLOW)
    x[2] = (vx + ((1 + x[9]) * a0 + x[4] + x[18]) * dt) / slows
    x[3] = (vy + ((1 + x[9]) * a1 + x[5] + x[19]) * dt) / slows
    x[0] += (vx + x[2]) * dt / 2
    x[1] += (vy + x[3]) * dt / 2
    _changes(x, 4, 10, x[4] - x[6], x[5] - x[7], vx, vy, dt, s.uneven_mm)
    _changes(x, 13, 15, x[13], x[14], vx, vy, dt, s.sight_way)
    _heavy_turn(x, vx, vy, dt, s)


@numba.njit(cache=True)
def _changes(x, i, j, ex, ey, vx, vy, dt, way):
    """What a ball meets as it rolls and is another after `way` mm (x[i:i + 2], off its mean by e; its slope x[j:j + 3]), dt s on: the pull of its place,
    the error of its sighting."""
    keep, back = _keeps(vx * vx + vy * vy, dt, way), dt / (way * way)
    x[j] = keep * (x[j] - back * ex * vx)
    x[j + 1] = keep * (x[j + 1] - back * (ex * vy + ey * vx) / 2)
    x[j + 2] = keep * (x[j + 2] - back * ey * vy)
    x[i] += (x[j] * vx + x[j + 1] * vy) * dt
    x[i + 1] += (x[j + 1] * vx + x[j + 2] * vy) * dt


@numba.njit(cache=True)
def _keeps(speed2, dt, way):
    """The share of such a slope that is left after dt s at that speed."""
    u = 1 + math.sqrt(speed2) * dt / way
    return 1 / (u * u)


@numba.njit(cache=True)
def _heavy_ab(phi):
    """(sin φ/φ, (1−cos φ)/φ² and their derivatives in φ) as polynomials in φ²: to the last bit for φ ≤ HEAVY_STEP, and no libm (the header's promise)."""
    u = phi * phi
    a = (((((-1.0 / 39916800.0) * u + 1.0 / 362880.0) * u - 1.0 / 5040.0) * u + 1.0 / 120.0) * u - 1.0 / 6.0) * u + 1.0
    b = (
        ((((-1.0 / 479001600.0) * u + 1.0 / 3628800.0) * u - 1.0 / 40320.0) * u + 1.0 / 720.0) * u - 1.0 / 24.0
    ) * u + 0.5
    da = ((((-5.0 / 39916800.0) * u + 4.0 / 362880.0) * u - 3.0 / 5040.0) * u + 2.0 / 120.0) * u - 1.0 / 6.0
    db = ((((-5.0 / 479001600.0) * u + 4.0 / 3628800.0) * u - 3.0 / 40320.0) * u + 2.0 / 720.0) * u - 1.0 / 24.0
    return a, b, 2.0 * phi * da, 2.0 * phi * db


@numba.njit(cache=True)
def _heavy_n(phi):
    """How many pieces of at most HEAVY_STEP a turn of φ rad is done in (capped: a step no tick takes)."""
    if phi <= 0.0:
        return 1
    n = int(phi / HEAVY_STEP) + 1
    return min(n, 4096)


@numba.njit(cache=True)
def _heavy_turn(x, vx, vy, dt, s):
    """The heavy vector turned by the way rolled this step: the exact rotation by (z × v̄/r)·dt (v̄ the step's mean speed, x[2:4] already the new one), in pieces of at most HEAVY_STEP rad. Its own function, apart from `_changes`: the pull of a place is another at another place, the heavy vector is another after a turn, turn or no turn of place."""
    c = dt / (2.0 * s.radius_mm)
    tx, ty = -(vy + x[3]) * c, (vx + x[2]) * c
    phi = math.sqrt(tx * tx + ty * ty)
    n = _heavy_n(phi)
    sx, sy = tx / n, ty / n
    a, b, _, _ = _heavy_ab(phi / n)
    for _ in range(n):
        hx, hy, hz = x[18], x[19], x[20]
        ux, uy, uz = sy * hz, -sx * hz, sx * hy - sy * hx
        x[18] = hx + a * ux + b * (sy * uz)
        x[19] = hy + a * uy - b * (sx * uz)
        x[20] = hz + a * uz + b * (sx * uy - sy * ux)


@numba.njit(cache=True)
def _dheavy(hx, hy, hz, dx, dy, dz, dphi, sx, sy, a, b, ap, bp):
    """∂(R h)/∂(one axis) of one substep's turn (θ = (sx, sy, 0)): dθ = (dx, dy, dz) the turn's derivative in that axis, dphi the angle's."""
    ux, uy, uz = sy * hz, -sx * hz, sx * hy - sy * hx
    wx, wy, wz = sy * uz, -sx * uz, sx * uy - sy * ux
    vx1, vy1, vz1 = dy * hz - dz * hy, dz * hx - dx * hz, dx * hy - dy * hx
    px, py, pz = dy * uz - dz * uy, dz * ux - dx * uz, dx * uy - dy * ux
    qx, qy, qz = sy * vz1, -sx * vz1, sx * vy1 - sy * vx1
    return (
        a * vx1 + b * (px + qx) + ap * dphi * ux + bp * dphi * wx,
        a * vy1 + b * (py + qy) + ap * dphi * uy + bp * dphi * wy,
        a * vz1 + b * (pz + qz) + ap * dphi * uz + bp * dphi * wz,
    )


@numba.njit(cache=True)
def _heavy_dv(hx, hy, hz, sx, sy, a, b, ap, bp, cs, dpx, dpy, r00, r01, r02, r10, r11, r12, r20, r21, r22, n):
    """∂(the turned heavy vector)/∂(the step's mean speed), through `n` identical substeps (each `_dheavy` at the vector as it stands, then carried by R)."""
    dv00 = dv01 = dv10 = dv11 = dv20 = dv21 = 0.0
    for _ in range(n):
        gx0, gx1, gx2 = _dheavy(hx, hy, hz, 0.0, cs, 0.0, dpx, sx, sy, a, b, ap, bp)
        gy0, gy1, gy2 = _dheavy(hx, hy, hz, -cs, 0.0, 0.0, dpy, sx, sy, a, b, ap, bp)
        ndv00 = r00 * dv00 + r01 * dv10 + r02 * dv20 + gx0
        ndv01 = r00 * dv01 + r01 * dv11 + r02 * dv21 + gy0
        ndv10 = r10 * dv00 + r11 * dv10 + r12 * dv20 + gx1
        ndv11 = r10 * dv01 + r11 * dv11 + r12 * dv21 + gy1
        ndv20 = r20 * dv00 + r21 * dv10 + r22 * dv20 + gx2
        ndv21 = r20 * dv01 + r21 * dv11 + r22 * dv21 + gy2
        dv00, dv01, dv10, dv11, dv20, dv21 = ndv00, ndv01, ndv10, ndv11, ndv20, ndv21
        nhx = r00 * hx + r01 * hy + r02 * hz
        nhy = r10 * hx + r11 * hy + r12 * hz
        nhz = r20 * hx + r21 * hy + r22 * hz
        hx, hy, hz = nhx, nhy, nhz
    return dv00, dv01, dv10, dv11, dv20, dv21


@numba.njit(cache=True)
def _heavy_pow(r00, r01, r02, r10, r11, r12, r20, r21, r22, n):
    """R (one substep's turn) to the n: the whole step's turn, by the same pieces `_heavy_turn` takes."""
    m00, m01, m02, m10, m11, m12, m20, m21, m22 = 1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0
    for _ in range(n):
        nm00 = r00 * m00 + r01 * m10 + r02 * m20
        nm01 = r00 * m01 + r01 * m11 + r02 * m21
        nm02 = r00 * m02 + r01 * m12 + r02 * m22
        nm10 = r10 * m00 + r11 * m10 + r12 * m20
        nm11 = r10 * m01 + r11 * m11 + r12 * m21
        nm12 = r10 * m02 + r11 * m12 + r12 * m22
        nm20 = r20 * m00 + r21 * m10 + r22 * m20
        nm21 = r20 * m01 + r21 * m11 + r22 * m21
        nm22 = r20 * m02 + r21 * m12 + r22 * m22
        m00, m01, m02, m10, m11, m12, m20, m21, m22 = nm00, nm01, nm02, nm10, nm11, nm12, nm20, nm21, nm22
    return m00, m01, m02, m10, m11, m12, m20, m21, m22


@numba.njit(cache=True)
def _heavy_slopes(F, x, vx, vy, wx, wy, dt, s):
    """`_heavy_turn`'s rows of F (18:21, and the place rows' share of them): the turn is by the step's mean speed, whose slopes (F[2:4]) are already there."""
    c = dt / (2.0 * s.radius_mm)
    tx, ty = -(vy + wy) * c, (vx + wx) * c
    phi = math.sqrt(tx * tx + ty * ty)
    n = _heavy_n(phi)
    sx, sy = tx / n, ty / n
    ps = phi / n
    a, b, ap, bp = _heavy_ab(ps)
    r00, r01, r02 = 1.0 - b * sy * sy, b * sx * sy, a * sy
    r10, r11, r12 = b * sx * sy, 1.0 - b * sx * sx, -a * sx
    r20, r21, r22 = -a * sy, a * sx, 1.0 - b * ps * ps
    cs = dt / (s.radius_mm * n)
    dpx = sy * cs / ps if ps > 0.0 else 0.0
    dpy = -sx * cs / ps if ps > 0.0 else 0.0
    dv00, dv01, dv10, dv11, dv20, dv21 = _heavy_dv(
        x[18], x[19], x[20], sx, sy, a, b, ap, bp, cs, dpx, dpy, r00, r01, r02, r10, r11, r12, r20, r21, r22, n
    )
    m00, m01, m02, m10, m11, m12, m20, m21, m22 = _heavy_pow(r00, r01, r02, r10, r11, r12, r20, r21, r22, n)
    for j in range(N):
        ax = 0.5 * F[2, j] + (0.5 if j == 2 else 0.0)
        ay = 0.5 * F[3, j] + (0.5 if j == 3 else 0.0)
        F[18, j] = dv00 * ax + dv01 * ay
        F[19, j] = dv10 * ax + dv11 * ay
        F[20, j] = dv20 * ax + dv21 * ay
    F[18, 18] += m00
    F[18, 19] += m01
    F[18, 20] += m02
    F[19, 18] += m10
    F[19, 19] += m11
    F[19, 20] += m12
    F[20, 18] += m20
    F[20, 19] += m21
    F[20, 20] += m22
    F[0, 18], F[1, 18] = F[2, 18] * dt / 2, F[3, 18] * dt / 2
    F[0, 19], F[1, 19] = F[2, 19] * dt / 2, F[3, 19] * dt / 2


@numba.njit(cache=True)
def slopes(x, a0, a1, dt, s):
    """F (N, N): what `ahead` makes of a small change of x (but for what _keeps owes to the speed)."""
    F = np.eye(N)
    vx, vy, f = x[2], x[3], x[8]
    speed2 = vx * vx + vy * vy
    n = math.sqrt(speed2 + SLOW * SLOW)
    slows = 1 + f * dt / n
    wx, wy = (vx + ((1 + x[9]) * a0 + x[4] + x[18]) * dt) / slows, (vy + ((1 + x[9]) * a1 + x[5] + x[19]) * dt) / slows
    turn = f * dt / (n * n * n * slows)
    F[2, 2], F[2, 3] = 1 / slows + turn * wx * vx, turn * wx * vy
    F[3, 2], F[3, 3] = turn * wy * vx, 1 / slows + turn * wy * vy
    F[2, 4] = F[3, 5] = dt / slows
    F[2, 18] = F[3, 19] = dt / slows
    F[2, 8], F[3, 8] = -wx * dt / (n * slows), -wy * dt / (n * slows)
    F[2, 9], F[3, 9] = a0 * dt / slows, a1 * dt / slows
    for j in range(2, 10):
        F[0, j], F[1, j] = F[2, j] * dt / 2, F[3, j] * dt / 2
    F[0, 2] += dt / 2
    F[1, 3] += dt / 2
    _changes_slopes(F, x, 4, 10, x[4] - x[6], x[5] - x[7], 6, vx, vy, dt, s.uneven_mm)
    _changes_slopes(F, x, 13, 15, x[13], x[14], -1, vx, vy, dt, s.sight_way)
    _heavy_slopes(F, x, vx, vy, wx, wy, dt, s)
    return F


@numba.njit(cache=True)
def _changes_slopes(F, x, i, j, ex, ey, mean, vx, vy, dt, way):
    """`_changes`'s rows of F; `mean`: where x has the mean that e is off by (-1: it is 0)."""
    keep, back = _keeps(vx * vx + vy * vy, dt, way), dt / (way * way)
    d = keep * back
    F[j, j] = F[j + 1, j + 1] = F[j + 2, j + 2] = keep
    F[j, 2], F[j, i] = -d * ex, -d * vx
    F[j + 2, 3], F[j + 2, i + 1] = -d * ey, -d * vy
    F[j + 1, 2], F[j + 1, i] = -d * ey / 2, -d * vy / 2
    F[j + 1, 3], F[j + 1, i + 1] = -d * ex / 2, -d * vx / 2
    if mean >= 0:
        F[j, mean], F[j + 2, mean + 1] = d * vx, d * vy
        F[j + 1, mean], F[j + 1, mean + 1] = d * vy / 2, d * vx / 2
    jxx, jyy = keep * (x[j] - back * ex * vx), keep * (x[j + 2] - back * ey * vy)
    jxy = keep * (x[j + 1] - back * (ex * vy + ey * vx) / 2)
    for k in range(2, N):
        F[i, k] += (vx * F[j, k] + vy * F[j + 1, k]) * dt
        F[i + 1, k] += (vx * F[j + 1, k] + vy * F[j + 2, k]) * dt
    F[i, 2] += jxx * dt
    F[i, 3] += jxy * dt
    F[i + 1, 2] += jxy * dt
    F[i + 1, 3] += jyy * dt


@numba.njit(cache=True)
def through(F, P):
    """F P Fᵀ into P."""
    Q = np.zeros((N, N))
    for i in range(N):
        for k in range(N):
            if F[i, k] != 0.0:
                for j in range(N):
                    Q[i, j] += F[i, k] * P[k, j]
    P[:] = 0.0
    for j in range(N):
        for k in range(N):
            if F[j, k] != 0.0:
                for i in range(N):
                    P[i, j] += Q[i, k] * F[j, k]


@numba.njit(cache=True)
def step(x, P, a0, a1, dt, s):
    """x and P of a ball that rolls, dt s on. What each step forgets of the pull, of the sighting's error and of their slopes is made up for, so that over a long
    way they are known as those of any place and any side are: `uneven`², `sight_mm`² and what that is to a slope."""
    F = slopes(x, a0, a1, dt, s)
    through(F, P)
    for i in range(2):
        P[2 + i, 2 + i] += s.accel * s.accel * dt
        P[6 + i, 6 + i] += LEVEL_WALK * LEVEL_WALK * dt
    P[8, 8] += DRAG_WALK * DRAG_WALK * dt
    for i in range(3):  # (the turn about the vertical and a slip in a hit, which the model leaves out)
        P[18 + i, 18 + i] += s.heavy_walk * s.heavy_walk * dt
    _made_up(F, P, 4, 10, s.uneven, s.uneven_mm)
    _made_up(F, P, 13, 15, s.sight_mm, s.sight_way)
    ahead(x, a0, a1, dt, s)


@numba.njit(cache=True)
def uneven_found(x, P, was, rolled, s):
    """The mean square (mm²/s⁴ per axis) of the pull of this ball's places about the level, found to be `was` before it rolled `rolled` mm more. What the filter
    says of a place is smaller than its pull by the share `told` of the prior that the frames have settled, and has some of the rest in it as its own error."""
    prior = s.uneven * s.uneven
    ex, ey = x[4] - x[6], x[5] - x[7]
    left = (P[4, 4] + P[5, 5] + P[6, 6] + P[7, 7] - 2 * P[4, 6] - 2 * P[5, 7]) / 2
    told = min(max(1 - left / prior, 0.0), 1.0)
    share = min(rolled / UNEVEN_WAY, 1.0)
    new = (ex * ex + ey * ey) / 2 - UNEVEN_OWN * told * (1 - told) * prior
    return max(was + share * (new - told * told * was), 0.0)


@numba.njit(cache=True)
def _made_up(F, P, i, j, sd, way):
    """What a step forgets of what `_changes` with the way, put back into P: any one's is `sd`."""
    var, slope = sd * sd, sd * sd / (way * way)
    of, any_ = (i, i + 1, j, j + 1, j + 2), (var, var, slope, slope / 2, slope)
    for a in range(5):
        P[of[a], of[a]] += any_[a]
        for b in range(5):
            for c in range(5):
                P[of[a], of[b]] -= F[of[a], of[c]] * any_[c] * F[of[b], of[c]]


@numba.njit(cache=True)
def _sighting_var(P, i):
    """The variance of what a frame sees along axis i: the place and the sighting error together."""
    return P[i, i] + P[13 + i, 13 + i] + 2 * P[i, 13 + i]


@numba.njit(cache=True)
def told(x, P, i, z, R):
    """Every number of x learns from a reading z of the place and its sighting error along axis i together, with the variance R beyond them."""
    K = (P[:, i] + P[:, 13 + i]) / (_sighting_var(P, i) + R)
    x += K * (z - x[i] - x[13 + i])
    P -= np.outer(K, (P[i] + P[13 + i]).copy())


@numba.njit(cache=True)
def told_alone(x, P, i, z, R):
    """x[i] alone learns from the reading: the others stay as they are, no surer than they were (Schmidt's filter)."""
    keep, was = R / (P[i, i] + R), P[i, i]
    x[i] = z + keep * (x[i] - z)
    P[i] *= keep
    P[:, i] *= keep
    P[i, i] = keep * was


@numba.njit(cache=True)
def line(Z, n, t0, t1):
    """The straight line through those of the last frames (n so far) exposed in [t0, t1]: (x, y, vx, vy at t1, σ of a speed for frames of σ 1,
    frames). σ is infinite where they do not reach over half of the time: such frames say nothing of the speed."""
    c = 0
    first, st, stt, sx, sy, stx, sty = t1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    for j in range(max(0, n - FRAMES), n):
        t = Z[j % FRAMES, 0]
        if not t0 <= t <= t1:
            continue
        first, d = min(first, t), t - t1
        c, st, stt = c + 1, st + d, stt + d * d
        sx, sy = sx + Z[j % FRAMES, 1], sy + Z[j % FRAMES, 2]
        stx, sty = stx + d * Z[j % FRAMES, 1], sty + d * Z[j % FRAMES, 2]
    if c < 3 or t1 - first < (t1 - t0) / 2:
        return 0.0, 0.0, 0.0, 0.0, math.inf, c
    D = c * stt - st * st
    at = (stt * sx - st * stx) / D, (stt * sy - st * sty) / D
    return *at, (c * stx - st * sx) / D, (c * sty - st * sy) / D, math.sqrt(c / D), c


@numba.njit(cache=True)
def _unsure(x, P, level2, s):
    """What x has of the level (with the variance level2), the drag and the gain may be wrong by as much as any ball's, and nothing is known of its place
    or of a sighting's error. The heavy vector stays the best guess (a ball that only seemed to be in a hand still faces that way) and is as unsure as one that a
    hand has turned: by the prior, or by its own length where that is more."""
    P[4:] = 0.0
    P[:, 4:] = 0.0
    uneven2 = s.uneven * s.uneven
    for i in range(2):
        x[4 + i] = x[6 + i]
        P[4 + i, 4 + i], P[6 + i, 6 + i] = level2 + uneven2, level2
        P[4 + i, 6 + i] = P[6 + i, 4 + i] = level2
        P[10 + 2 * i, 10 + 2 * i] = uneven2 / (s.uneven_mm * s.uneven_mm)
    P[8, 8], P[9, 9], P[11, 11] = s.drag_sd * s.drag_sd, s.gain_sd * s.gain_sd, P[10, 10] / 2
    mag2 = x[18] * x[18] + x[19] * x[19] + x[20] * x[20]  # (as `_unlearns` left it; 0 for a ball just found)
    heavy2 = max(
        s.heavy_sd * s.heavy_sd, mag2 / 3.0
    )  # (never surer than the prior: a like-sized heavy ball put down by a hand is still to be found)
    for i in range(3):
        P[18 + i, 18 + i] = heavy2
    x[10:18] = 0.0


@numba.njit(cache=True)
def forget_heavy(x, P, Z, s):
    """A heavy vector learnt at another ball's radius: nothing of it is kept, neither its facing nor its length, and not the frames' memory of it either
    (else `_unlearns` would bring it back)."""
    x[18:21] = 0.0
    P[18:21] = 0.0
    P[:, 18:21] = 0.0
    for i in range(3):
        P[18 + i, 18 + i] = s.heavy_sd * s.heavy_sd
    Z[:, 7:10] = 0.0


@numba.njit(cache=True)
def begin(x, P, m, Z, t, z0, z1, blur, level, s):
    """A ball first seen at z at t (`blur`: as in `seen`), on a plate whose `level` is (x, y, variance): what is believed of any ball."""
    x[:] = 0.0
    x[0], x[1], x[6], x[7], x[8] = z0, z1, level[0], level[1], s.drag0
    P[:4] = 0.0
    P[:, :4] = 0.0
    for i in range(2):
        P[i, i], P[2 + i, 2 + i] = s.meas_mm * s.meas_mm + blur, s.v0 * s.v0
    _unsure(x, P, level[2], s)
    m[LIES], m[AT], m[COUNT], m[MISS], m[ODD] = 0.0, NOWHERE, 0.0, 1.0, 0.0
    _keep(x, m, Z, t, z0, z1)


@numba.njit(cache=True)
def _keep(x, m, Z, t, z0, z1):
    """The frame put with the last ones, and what x says before it is told of it."""
    j = int(m[COUNT]) % FRAMES
    Z[j, 0], Z[j, 1], Z[j, 2], Z[j, 3:7] = t, z0, z1, x[6:10]
    Z[j, 7:10] = x[18:21]
    m[COUNT] += 1


@numba.njit(cache=True)
def _noise(m, Z, t, z0, z1, s):
    """The noise the frames show, of this one before it is kept: its miss from the parabola through the three before it is noise alone (a ball under a constant
    acceleration lies on one), with the variance noise·(1 + Σ wᵢ²), wᵢ the parabola's weights at t. The noise is the one that half of them are within: one
    misdetection spoils four parabolas, and a mean of them would grow as long as there is one in 16."""
    n = int(m[COUNT])
    if n < 3:
        return
    a, b, c = Z[(n - 3) % FRAMES], Z[(n - 2) % FRAMES], Z[(n - 1) % FRAMES]
    if t - a[0] >= NOISE_GAP:
        return
    wa = (t - b[0]) * (t - c[0]) / ((a[0] - b[0]) * (a[0] - c[0]))
    wb = (t - a[0]) * (t - c[0]) / ((b[0] - a[0]) * (b[0] - c[0]))
    wc = (t - a[0]) * (t - b[0]) / ((c[0] - a[0]) * (c[0] - b[0]))
    ex = z0 - (wa * a[1] + wb * b[1] + wc * c[1])
    ey = z1 - (wa * a[2] + wb * b[2] + wc * c[2])
    within = (ex * ex + ey * ey) / 2 / (1 + wa * wa + wb * wb + wc * wc) < HALF * m[NOISE]
    m[NOISE] = max(
        m[NOISE] * (1 - s.adapt if within else 1 + s.adapt), s.meas_mm * s.meas_mm / (s.adapt_scale * s.adapt_scale)
    )


@numba.njit(cache=True)
def _rolls(x, P, m, on, R, sv):
    """The ball that lay rolls: where the line `on` (of sightings) says and as fast, to within sv mm/s."""
    m[LIES] = 0.0
    x[0], x[1], x[2], x[3] = on[0] - x[13], on[1] - x[14], on[2], on[3]
    P[:4] = 0.0
    P[:, :4] = 0.0
    for i in range(2):
        P[i, i], P[2 + i, 2 + i] = 4 * R / on[5], sv * sv


@numba.njit(cache=True)
def _lay(x, P, m, Z, t, z0, z1, blur, a0, a1, R, s):
    """A frame of a ball that lay: it rolls, or it lies on where its frames have it."""
    n, sig = int(m[COUNT]), math.sqrt(m[NOISE] + blur)
    far = max(OFF_MM, 4 * sig)
    dx, dy, last = z0 - m[AT], z1 - m[AT + 1], Z[(n - 2) % FRAMES]
    if dx * dx + dy * dy > far * far:
        lx, ly = last[1] - m[AT], last[2] - m[AT + 1]
        on = line(Z, n, t - OFF_S, t)
        dx, dy = on[0] - m[AT], on[1] - m[AT + 1]
        if on[4] < math.inf and dx * dx + dy * dy > 0.49 * far * far and lx * lx + ly * ly > far * far / 9:
            _rolls(x, P, m, on, R, max(15.0, 2 * on[4] * sig))
        return
    if t - m[SINCE] >= CREEP_S - STILL_S:  # (all of them of a ball that lay)
        on = line(Z, n, t - CREEP_S, t)
        v = math.sqrt(on[2] * on[2] + on[3] * on[3])
        if v > CREEP_V + 3 * on[4] * sig:
            _rolls(x, P, m, on, R, 5.0)
            sd = max(CREEP_SAYS * x[8], SAYS_MIN)
            told_alone(x, P, 4, x[8] * on[2] / v - (1 + x[9]) * a0 - x[18], sd * sd)
            told_alone(x, P, 5, x[8] * on[3] / v - (1 + x[9]) * a1 - x[19], sd * sd)
            return
    m[AT] += 0.05 * (z0 - m[AT])
    m[AT + 1] += 0.05 * (z1 - m[AT + 1])
    x[0], x[1] = m[AT] - x[13], m[AT + 1] - x[14]


@numba.njit(cache=True)
def _odd(x, P, m, Z, t, z0, z1, R, s):
    """Whether a frame is passed over. The camera finds a ball beside itself in some frames, and back in the next one or two: one that misses a rolling ball's
    forecast by more than ODD_SD of what the frames before missed it by is odd, and only the third odd one in a row is believed. Where nothing that is known of
    the ball can have brought it there (`far`; for a ball that lay the one way to be odd) that one is not believed either, but where the three lie on one line,
    as two always do: then the ball was hit. It is where they say, and as fast as the time they span can tell, against `v0`. Three that agree with nothing, not
    with each other either, and the last of them within BESIDE, are a camera that has got worse: the noise is taken for twice as much, until they agree again.
    After an odd one what pulls the ball may be any ball's, not only what this one's places have shown."""
    dx, dy, n = z0 - x[0] - x[13], z1 - x[1] - x[14], m[ODD]
    off = dx * dx + dy * dy
    miss = off / ((_sighting_var(P, 0) + _sighting_var(P, 1)) / 2 + R)
    far = miss > ODD_SD * ODD_SD
    if not far:
        m[MISS] = max(m[MISS] * (1 - s.adapt if miss < 2 * HALF * m[MISS] else 1 + s.adapt), MISS_MIN)
        if miss <= ODD_SD * ODD_SD * (1.0 if m[LIES] > 0 else m[MISS]):
            m[ODD] = 0.0
            return False
    if m[LIES] == 0:  # (a hand that takes up a smooth ball is not known for one from what this ball's places pull by)
        for i in (4, 5):
            P[i, i] += max(HAND_PULL * HAND_PULL / 4 - s.uneven * s.uneven, 0.0)
    a, b = m[ODDS : ODDS + 3], m[ODDS + 3 : ODDS + 6]
    if far and n == 2:
        span = t - a[0]
        vx, vy, w = (z0 - a[1]) / span, (z1 - a[2]) / span, (b[0] - a[0]) / span
        dx, dy = b[1] - (1 - w) * a[1] - w * z0, b[2] - (1 - w) * a[2] - w * z1
        if dx * dx + dy * dy <= ODD_SD * ODD_SD * R * (1 + w * w + (1 - w) * (1 - w)):
            _keep(x, m, Z, a[0], a[1], a[2])
            _keep(x, m, Z, b[0], b[1], b[2])
            _keep(x, m, Z, t, z0, z1)
            shows = 2 * R / (span * span)
            w = s.v0 * s.v0 / (s.v0 * s.v0 + shows)
            _rolls(x, P, m, (z0, z1, x[2] + w * (vx - x[2]), x[3] + w * (vy - x[3]), 0.0, 4), R, math.sqrt(w * shows))
            m[ODD] = 0.0
            return True
        if off < BESIDE * BESIDE:
            m[NOISE] *= 2
    a[:] = b
    b[0], b[1], b[2] = t, z0, z1
    m[ODD] = min(n + 1, 2.0)
    return far or n < 2


@numba.njit(cache=True)
def _hit(x, P, m, Z, said, z0, z1, R, now, s):
    """Whether a frame that `_odd` passed over is what a ball would show that was hit: far off for a frame of its noise, but near enough to have seen the ball
    (BESIDE). `now` is then the ball there, as fast as it must have gone since the last frame that was kept (as far as they can tell, against `v0`; the frame
    is no younger than it is `said` to be), until the next frame. The third one decides what is remembered; a plate that waits for it lets the ball go on for
    as long. A frame that is taken for a hit by mistake turns the plate for one frame's time, at no more than its rate bound."""
    dx, dy = z0 - x[0] - x[13], z1 - x[1] - x[14]
    off = dx * dx + dy * dy
    if not ODD_SD * ODD_SD * ((_sighting_var(P, 0) + _sighting_var(P, 1)) / 2 + R) < off < BESIDE * BESIDE:
        return False
    gap = said - Z[(int(m[COUNT]) - 1) % FRAMES, 0]
    w = s.v0 * s.v0 / (s.v0 * s.v0 + 2 * R / (gap * gap))
    now[0], now[1], now[2], now[3] = z0 - x[13], z1 - x[14], x[2] + w * dx / gap, x[3] + w * dy / gap
    return True


@numba.njit(cache=True)
def holds(x, P):
    """Whether the ball is known to have a friction that can hold it."""
    return x[8] - math.sqrt(P[8, 8]) >= FAINT


@numba.njit(cache=True)
def _stands(x, P, m, Z, t):
    """Whether a ball's last frames show no speed, and where they have it: (yes, x, y)."""
    n = int(m[COUNT])
    on = line(Z, n, t - STILL_S, t)
    v = math.sqrt(on[2] * on[2] + on[3] * on[3])
    if holds(x, P):
        yes = v < STILL_V + 1.5 * on[4] * math.sqrt(m[NOISE]) < math.inf
    else:
        was = line(Z, n, t - 2 * STILL_S, t - STILL_S)
        v = max(v, math.sqrt(was[2] * was[2] + was[3] * was[3]))
        yes = x[8] >= FAINT and v < UNSURE_V and max(on[4], was[4]) < math.inf
    return yes, on[0] - on[2] * STILL_S / 2, on[1] - on[3] * STILL_S / 2


@numba.njit(cache=True)
def _unlearns(x, m, Z, t):
    """The level, the drag, the gain and the heavy vector's length are again as they were at t: what the ball has done since was not its own. The heavy vector
    has turned with it since, and faces as it does now."""
    n = int(m[COUNT])
    for j in range(max(0, n - FRAMES), n):
        if Z[j % FRAMES, 0] >= t:
            x[6:10] = Z[j % FRAMES, 3:7]
            was, now = Z[j % FRAMES, 7:10], x[18:21]
            size = math.sqrt(now[0] * now[0] + now[1] * now[1] + now[2] * now[2])
            if size > 0.0:
                x[18:21] = now * (math.sqrt(was[0] * was[0] + was[1] * was[1] + was[2] * was[2]) / size)
            break
    for j in range(FRAMES):
        Z[j, 3:7] = x[6:10]
        Z[j, 7:10] = x[18:21]


@numba.njit(cache=True)
def _not_its_own(x, a0, a1, was):
    """Whether the ball goes as none does by itself: it would take a pull no place has, with the level, the drag and the gain as they `was` at the oldest of
    its last frames (what they have changed by since then, under the tilt's pull a, may be the hand's too)."""
    n, gain, drag = math.sqrt(x[2] * x[2] + x[3] * x[3] + SLOW * SLOW), x[9] - was[6], x[8] - was[5]
    ex = x[4] - was[3] + (x[18] - was[7]) + gain * a0 - drag * x[2] / n
    ey = x[5] - was[4] + (x[19] - was[8]) + gain * a1 - drag * x[3] / n
    return ex * ex + ey * ey > HAND_PULL * HAND_PULL


@numba.njit(cache=True)
def frame(x, P, m, Z, t, z0, z1, R, blur, a0, a1, s):
    """A frame exposed at t, the instant x is at, saw the ball at z, with the variance R, of which `blur` (mm²) is beyond every frame's; a: the tilt's pull then."""
    _noise(m, Z, t, z0, z1, s)  # (of an odd one too: where most are odd, the camera has got worse)
    if _odd(x, P, m, Z, t, z0, z1, R, s):
        return
    _keep(x, m, Z, t, z0, z1)
    if m[LIES] > 0:
        _lay(x, P, m, Z, t, z0, z1, blur, a0, a1, R, s)
        return
    told(x, P, 0, z0, R)
    told(x, P, 1, z1, R)
    x[8] = min(max(x[8], 0.0), DRAG_MAX)
    x[9] = min(max(x[9], -GAIN_MAX), GAIN_MAX)
    was = Z[max(0, int(m[COUNT]) - FRAMES) % FRAMES]
    if _not_its_own(x, a0, a1, was):
        _unlearns(x, m, Z, was[0])
        _unsure(x, P, s.level0 * s.level0, s)
    lean = math.sqrt(x[6] * x[6] + x[7] * x[7])
    if lean > s.level0:  # (more than any base leans)
        x[6], x[7] = x[6] * s.level0 / lean, x[7] * s.level0 / lean
    if x[2] * x[2] + x[3] * x[3] >= STOPS_V * STOPS_V:
        return
    yes, px, py = _stands(x, P, m, Z, t)
    if yes:
        elsewhere = math.hypot(px - m[AT], py - m[AT + 1]) > 2 * s.uneven_mm
        m[LIES], m[AT], m[AT + 1], m[SINCE] = 1.0, px, py, t
        x[0], x[1], x[2], x[3] = px - x[13], py - x[14], 0.0, 0.0
        _unlearns(x, m, Z, t - STILL_S)  # (it stood all that time)
        zx, zy, most = -(1 + x[9]) * a0 - x[18], -(1 + x[9]) * a1 - x[19], HAND_PULL
        if (zx - x[6]) ** 2 + (zy - x[7]) ** 2 > most * most:  # (held by something else, it says nothing)
            x[4], x[5] = x[6], x[7]
            return
        sd, own = max(SAYS * x[8], SAYS_MIN), x[8] + math.sqrt(P[8, 8])
        if elsewhere and (zx - x[6]) ** 2 + (zy - x[7]) ** 2 <= own * own:  # (its drag alone may have stopped it)
            told_alone(x, P, 6, zx, sd * sd + s.uneven * s.uneven)
            told_alone(x, P, 7, zy, sd * sd + s.uneven * s.uneven)
        told_alone(x, P, 4, zx, sd * sd)
        told_alone(x, P, 5, zy, sd * sd)


@numba.njit(cache=True)
def on(x, A, t, s):
    """x of a ball that rolls from t to the end of the inputs A: rows of (from, to, pull x, pull y), one after the other."""
    for i in range(len(A)):
        dt = A[i, 1] - max(A[i, 0], t)
        if dt > 0:
            ahead(x, A[i, 2], A[i, 3], dt, s)


@numba.njit(cache=True)
def seen(x, P, m, Z, A, at, t, said, z0, z1, blur, now, s):
    """A frame exposed at t (`frame`; at `said` by the camera, see BallKF._taken): x and P from their instant `at` to it by the inputs A (`on`), corrected by it;
    and on to the end of A, into `now`. Whether `now` is a ball just hit (`_hit`)."""
    a0, a1 = A[0, 2], A[0, 3]
    for i in range(len(A)):
        if A[i, 0] >= t:
            break
        a0, a1 = A[i, 2], A[i, 3]
        dt = min(A[i, 1], t) - max(A[i, 0], at)
        if dt > 0 and m[LIES] == 0:
            step(x, P, a0, a1, dt, s)
    R, kept = max(s.meas_mm * s.meas_mm, s.adapt_scale * s.adapt_scale * m[NOISE]) + blur, m[COUNT]
    frame(x, P, m, Z, t, z0, z1, R, blur, a0, a1, s)
    now[:] = x
    hit = m[COUNT] == kept and _hit(x, P, m, Z, said, z0, z1, R, now, s)
    if hit or m[LIES] == 0:
        on(now, A, t, s)
    return hit
