"""The steps of the ball's filter, compiled; the model they stand for is control/estimator.py's. No call here is answered by the platform's math
library (`math.sqrt` is IEEE's), so their results are the same bits on every platform (tests/test_kfkernel.py).

    x (16,)          the ball: place 0:2, speed 2:4, pull 4:6, level 6:8, drag 8, gain 9, slope of the pull 10:13 (xx, xy, yy),
                     heavy side 13:16 (its pull in the plate frame: plane 13:15, normal 15; mm/s²)
    P (16, 16)       its covariance
    m (14,)          what else is known of it: LIES, AT (2), NOISE, COUNT, SINCE, MISS, ODD, ODDS (2 × 3)
    Z (FRAMES, 7)    its last frames, a ring: (t, x, y); the odd ones are not among them; and level, drag and gain as they were told before each
    s                KFSpec's numbers by name
"""

from __future__ import annotations

import math

import numba
import numpy as np

from control.ballgate import SAME
from source.jitcache import fresh

fresh(__file__)

N = 16
TURN = 0.125  # rad per substep at the initial speed, up to 128 substeps on a stall
# Roll ds/r has fractional phase error dr/r. BallSize averages up to 50 views but snaps to the prior within SAME.
# Assume a uniform residual in that band, plus the detector's 1.5% p95 × 1.15 in radius (ballgate.py), correlated
# across views. Allow 1% slip (plant/multirate.py: 0.18% single-rate, 2.6% coarser) and 0.2 rad/s unseen spin
# at 10 rad/s roll. Independent RMS errors, persistent along the path: one radian of error after ~19 rad rolled.
HEAVY_RAD = 1 / math.sqrt(SAME**2 / 3 + (0.015 * 1.15 / 1.96) ** 2 + 0.01**2 + (0.2 / 10) ** 2)
# m: 1 while it lies; where it does, or did last (mm); the frames' noise (mm²); how many; since when it lies; what the frames miss its forecast by, as a
# share of the variance that is expected of it; how many odd ones came in a row (2 at most), and the last two of them: (t, x, y) each, the older first
LIES, AT, NOISE, COUNT, SINCE, MISS, ODD, ODDS, M = 0, 1, 3, 4, 5, 6, 7, 8, 14
NOWHERE = 1e6  # mm, for a ball that did not lie yet
FRAMES = 64  # kept: CREEP_S of them at 200 a second

SLOW = 8.0  # mm/s: the speed about which the drag turns round with the ball
# mm/s² and a share: no ball rolls worse, none feels a tilt more differently from the one the host takes it for
DRAG_MAX, GAIN_MAX = 1000.0, 0.3
# × `uneven`: no place pulls a ball farther than this off the plate's level: what seems to is a hand that holds the ball, or carries it (`_not_its_own`)
PULL_SD = 2.0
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
def _turns(x, dt, s):
    """Subdivide long rolls, bounding the work even for a stale input."""
    n = int(math.sqrt(x[2] * x[2] + x[3] * x[3]) * dt / s.radius_mm / TURN) + 1
    return min(n, 128)


@numba.njit(cache=True)
def _rotation(q):
    """For q = angle², coefficients of I + a A + b A² and their q derivatives (A is the roll's cross product).
    The [2/2] Padé rotation preserves length without libm. Otherwise even a small gain per step adds to the prior."""
    w = 1 - q / 12
    b = 0.5 / (w * w + q / 4)
    db = 2 * b * b * (w / 6 - 0.25)
    return 2 * w * b, b, 2 * w * db - b / 6, db


@numba.njit(cache=True)
def _memory(angle):
    """exp(-angle/HEAVY_RAD) and its derivative. Taylor error below 2e-16 at TURN, no libm."""
    u = angle / HEAVY_RAD
    fourth = 1 - u + u * u * (0.5 - u * (1 / 6 - u / 24))
    return fourth - u**5 / 120, -fourth / HEAVY_RAD


@numba.njit(cache=True)
def _ahead1(x, a0, a1, dt, s):
    vx, vy = x[2], x[3]
    speed2 = vx * vx + vy * vy
    slows = 1 + x[8] * dt / math.sqrt(speed2 + SLOW * SLOW)
    x[2] = (vx + ((1 + x[9]) * a0 + x[4]) * dt) / slows
    x[3] = (vy + ((1 + x[9]) * a1 + x[5]) * dt) / slows
    x[0] += (vx + x[2]) * dt / 2
    x[1] += (vy + x[3]) * dt / 2
    # The roll axis is z × v. The place's pull is the total less level and the old planar heavy side.
    dx, dy = vx * dt / s.radius_mm, vy * dt / s.radius_mm
    q = dx * dx + dy * dy
    a, b, _, _ = _rotation(q)
    kept, _ = _memory(math.sqrt(q))
    h0, h1, h2 = x[13], x[14], x[15]
    along = dx * h0 + dy * h1
    plane = a * h2 - b * along
    x[13], x[14] = kept * (h0 + dx * plane), kept * (h1 + dy * plane)
    x[15] = kept * ((1 - b * q) * h2 - a * along)
    keep, back = _keeps(speed2, dt, s), dt / (s.uneven_mm * s.uneven_mm)
    ex, ey = x[4] - h0 - x[6], x[5] - h1 - x[7]
    x[10] = keep * (x[10] - back * ex * vx)
    x[11] = keep * (x[11] - back * (ex * vy + ey * vx) / 2)
    x[12] = keep * (x[12] - back * ey * vy)
    x[4] += (x[10] * vx + x[11] * vy) * dt + x[13] - h0
    x[5] += (x[11] * vx + x[12] * vy) * dt + x[14] - h1
    return kept


@numba.njit(cache=True)
def ahead(x, a0, a1, dt, s):
    """x of a ball that rolls, dt s on under the tilt's pull a. Implicit in what damps (the drag, and the way over which a place's pull is forgotten), so a
    late tick or a fast ball, which make a long step, do not set it swinging. Return the retained fraction of the side."""
    n = _turns(x, dt, s)
    h, kept = dt / n, 1.0
    for _ in range(n):
        kept *= _ahead1(x, a0, a1, h, s)
    return kept


@numba.njit(cache=True)
def _keeps(speed2, dt, s):
    """The share of the pull's slope that is left after dt s at that speed."""
    u = 1 + math.sqrt(speed2) * dt / s.uneven_mm
    return 1 / (u * u)


@numba.njit(cache=True)
def _turn_slopes(F, x, dt, s):
    """The decaying rotation and its velocity derivative, also in the total pull as the change of the planar side."""
    dx, dy = x[2] * dt / s.radius_mm, x[3] * dt / s.radius_mm
    q = dx * dx + dy * dy
    a, b, da, db = _rotation(q)
    angle = math.sqrt(q)
    kept, dk = _memory(angle)
    along, z = dx * x[13] + dy * x[14], x[15]
    plane, normal = a * z - b * along, (1 - b * q) * z - a * along
    F[13, 13], F[14, 14] = kept * (1 - b * dx * dx), kept * (1 - b * dy * dy)
    F[13, 14] = F[14, 13] = -kept * b * dx * dy
    F[13, 15], F[14, 15] = kept * a * dx, kept * a * dy
    F[15, 13], F[15, 14], F[15, 15] = -F[13, 15], -F[14, 15], kept * (1 - b * q)
    for j, d in enumerate((dx, dy)):
        fade = dk * d / angle if angle > 0 else 0.0
        dp = 2 * d * (da * z - db * along) - b * x[13 + j]
        dn = -2 * d * ((b + q * db) * z + da * along) - a * x[13 + j]
        for i, u in enumerate((dx, dy)):
            slope = u * dp + (plane if i == j else 0.0)
            F[13 + i, 2 + j] = (kept * slope + fade * (x[13 + i] + u * plane)) * dt / s.radius_mm
        F[15, 2 + j] = (kept * dn + fade * normal) * dt / s.radius_mm
    for i in range(2):
        for c in (2, 3, 13, 14, 15):
            F[4 + i, c] += F[13 + i, c]
        F[4 + i, 13 + i] -= 1


@numba.njit(cache=True)
def _slopes1(x, a0, a1, dt, s):
    """F (N, N) of one `_ahead1` step: what it makes of a small change of x."""
    F = np.eye(N)
    vx, vy, f = x[2], x[3], x[8]
    speed2 = vx * vx + vy * vy
    n = math.sqrt(speed2 + SLOW * SLOW)
    slows = 1 + f * dt / n
    wx, wy = (vx + ((1 + x[9]) * a0 + x[4]) * dt) / slows, (vy + ((1 + x[9]) * a1 + x[5]) * dt) / slows
    turn = f * dt / (n * n * n * slows)
    F[2, 2], F[2, 3] = 1 / slows + turn * wx * vx, turn * wx * vy
    F[3, 2], F[3, 3] = turn * wy * vx, 1 / slows + turn * wy * vy
    F[2, 4] = F[3, 5] = dt / slows
    F[2, 8], F[3, 8] = -wx * dt / (n * slows), -wy * dt / (n * slows)
    F[2, 9], F[3, 9] = a0 * dt / slows, a1 * dt / slows
    for j in range(2, 10):
        F[0, j], F[1, j] = F[2, j] * dt / 2, F[3, j] * dt / 2
    F[0, 2] += dt / 2
    F[1, 3] += dt / 2
    keep, back = _keeps(speed2, dt, s), dt / (s.uneven_mm * s.uneven_mm)
    ex, ey, d = x[4] - x[13] - x[6], x[5] - x[14] - x[7], keep * back  # the place's pull off its level
    F[10, 10] = F[11, 11] = F[12, 12] = keep
    F[10, 2], F[10, 4], F[10, 6] = -d * ex, -d * vx, d * vx
    F[12, 3], F[12, 5], F[12, 7] = -d * ey, -d * vy, d * vy
    F[11, 2], F[11, 4], F[11, 6] = -d * ey / 2, -d * vy / 2, d * vy / 2
    F[11, 3], F[11, 5], F[11, 7] = -d * ex / 2, -d * vx / 2, d * vx / 2
    F[10, 13], F[12, 14] = d * vx, d * vy
    F[11, 13], F[11, 14] = d * vy / 2, d * vx / 2
    bxx, byy = x[10] - back * ex * vx, x[12] - back * ey * vy
    bxy = x[11] - back * (ex * vy + ey * vx) / 2
    jxx, jyy, jxy = keep * bxx, keep * byy, keep * bxy
    if speed2 > 0:
        q = math.sqrt(speed2) * dt / s.uneven_mm
        dk = -2 * keep * dt / s.uneven_mm / (math.sqrt(speed2) * (1 + q))
        F[10, 2] += dk * vx * bxx
        F[10, 3] += dk * vy * bxx
        F[11, 2] += dk * vx * bxy
        F[11, 3] += dk * vy * bxy
        F[12, 2] += dk * vx * byy
        F[12, 3] += dk * vy * byy
    for j in range(2, N):
        F[4, j] += (vx * F[10, j] + vy * F[11, j]) * dt
        F[5, j] += (vx * F[11, j] + vy * F[12, j]) * dt
    F[4, 2] += jxx * dt
    F[4, 3] += jxy * dt
    F[5, 2] += jxy * dt
    F[5, 3] += jyy * dt
    _turn_slopes(F, x, dt, s)
    return F


@numba.njit(cache=True)
def slopes(x, a0, a1, dt, s):
    """F (N, N) of `ahead`: its steps composed, as it subdivides them."""
    n = _turns(x, dt, s)
    if n == 1:
        return _slopes1(x, a0, a1, dt, s)
    h, y = dt / n, x.copy()
    F = _slopes1(y, a0, a1, h, s)
    for _ in range(1, n):
        _ahead1(y, a0, a1, h, s)
        G = _slopes1(y, a0, a1, h, s)
        nxt = np.zeros((N, N))
        for i in range(N):
            for k in range(N):
                if G[i, k] != 0.0:
                    for j in range(N):
                        nxt[i, j] += G[i, k] * F[k, j]
        F = nxt
    return F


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
    """x and P of a ball that rolls, dt s on. What each step forgets of the pull and of its slope is made up for, so that over a long way they are known as
    those of any place are: `uneven`² and what that is to a slope; and of the heavy side (HEAVY_RAD): `heavy`², jointly with the pull."""
    F = slopes(x, a0, a1, dt, s)
    through(F, P)
    for i in range(2):
        P[2 + i, 2 + i] += s.accel * s.accel * dt
        P[6 + i, 6 + i] += LEVEL_WALK * LEVEL_WALK * dt
    P[8, 8] += DRAG_WALK * DRAG_WALK * dt
    pull2 = s.uneven * s.uneven
    slope2 = pull2 / (s.uneven_mm * s.uneven_mm)
    of, any_ = (4, 5, 10, 11, 12), (pull2, pull2, slope2, slope2 / 2, slope2)
    for i in range(5):
        P[of[i], of[i]] += any_[i]
        for j in range(5):
            for k in range(5):
                P[of[i], of[j]] -= F[of[i], of[k]] * any_[k] * F[of[j], of[k]]
    kept = ahead(x, a0, a1, dt, s)
    _side_variance(P, (1 - kept * kept) * s.heavy * s.heavy)


@numba.njit(cache=True)
def _side_variance(P, variance):
    """The same random increment enters the side and the pull, leaving pull − side unchanged."""
    for i in range(2):
        P[4 + i, 4 + i] += variance
        P[4 + i, 13 + i] += variance
        P[13 + i, 4 + i] += variance
    for i in range(3):
        P[13 + i, 13 + i] += variance


@numba.njit(cache=True)
def told(x, P, i, z, R):
    """Every number of x learns from a reading z of x[i] with the variance R."""
    K = P[:, i] / (P[i, i] + R)
    x += K * (z - x[i])
    P -= np.outer(K, P[i].copy())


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
    """What x has of the level (with the variance level2), the drag and the gain may be wrong by as much as any ball's, and nothing is known of its place."""
    P[4:] = 0.0
    P[:, 4:] = 0.0
    uneven2 = s.uneven * s.uneven
    for i in range(2):
        x[4 + i] = x[6 + i]
        P[4 + i, 4 + i], P[6 + i, 6 + i] = level2 + uneven2, level2
        P[4 + i, 6 + i] = P[6 + i, 4 + i] = level2
        P[10 + 2 * i, 10 + 2 * i] = uneven2 / (s.uneven_mm * s.uneven_mm)
    P[8, 8], P[9, 9], P[11, 11] = s.drag_sd * s.drag_sd, s.gain_sd * s.gain_sd, P[10, 10] / 2
    x[10:] = 0.0
    _side_variance(P, s.heavy * s.heavy)


@numba.njit(cache=True)
def _forget_side(x, P, s, lying):
    """Remove the old side from the total on both axes of P before adding an independent one."""
    # At rest the holding tilt told us the total directly, regardless of how it was split.
    if not lying:
        x[4:6] -= x[13:15]
    x[13:16] = 0.0
    P[4:6, :] -= P[13:15, :]
    P[:, 4:6] -= P[:, 13:15]
    P[13:16, :] = 0.0
    P[:, 13:16] = 0.0
    _side_variance(P, s.heavy * s.heavy)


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
    Z[j, 0], Z[j, 1], Z[j, 2], Z[j, 3:] = t, z0, z1, x[6:10]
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
    """The ball that lay rolls: where the line `on` says and as fast, to within sv mm/s."""
    m[LIES] = 0.0
    x[0], x[1], x[2], x[3] = on[0], on[1], on[2], on[3]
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
            told_alone(x, P, 4, x[8] * on[2] / v - (1 + x[9]) * a0, sd * sd)
            told_alone(x, P, 5, x[8] * on[3] / v - (1 + x[9]) * a1, sd * sd)
            return
    m[AT] += 0.05 * (z0 - m[AT])
    m[AT + 1] += 0.05 * (z1 - m[AT + 1])
    x[0], x[1] = m[AT], m[AT + 1]


@numba.njit(cache=True)
def _odd(x, P, m, Z, t, z0, z1, R, s):
    """Whether a frame is passed over. The camera finds a ball beside itself in some frames, and back in the next one or two: one that misses a rolling ball's
    forecast by more than ODD_SD of what the frames before missed it by is odd, and only the third odd one in a row is believed. Where nothing that is known of
    the ball can have brought it there (`far`; for a ball that lay the one way to be odd) that one is not believed either, but where the three lie on one line,
    as two always do: then the ball was hit. It is where they say, and as fast as the time they span can tell, against `v0`. Three that agree with nothing, not
    with each other either, and the last of them within BESIDE, are a camera that has got worse: the noise is taken for twice as much, until they agree again."""
    dx, dy, n = z0 - x[0], z1 - x[1], m[ODD]
    off = dx * dx + dy * dy
    miss = off / ((P[0, 0] + P[1, 1]) / 2 + R)
    far = miss > ODD_SD * ODD_SD
    if not far:
        m[MISS] = max(m[MISS] * (1 - s.adapt if miss < 2 * HALF * m[MISS] else 1 + s.adapt), MISS_MIN)
        if miss <= ODD_SD * ODD_SD * (1.0 if m[LIES] > 0 else m[MISS]):
            m[ODD] = 0.0
            return False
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
            _forget_side(x, P, s, False)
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
    dx, dy = z0 - x[0], z1 - x[1]
    off = dx * dx + dy * dy
    if not ODD_SD * ODD_SD * ((P[0, 0] + P[1, 1]) / 2 + R) < off < BESIDE * BESIDE:
        return False
    gap = said - Z[(int(m[COUNT]) - 1) % FRAMES, 0]
    w = s.v0 * s.v0 / (s.v0 * s.v0 + 2 * R / (gap * gap))
    now[0], now[1], now[2], now[3] = z0, z1, x[2] + w * dx / gap, x[3] + w * dy / gap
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
    """The level, the drag and the gain are again as they were at t: what the ball has done since was not its own."""
    n = int(m[COUNT])
    for j in range(max(0, n - FRAMES), n):
        if Z[j % FRAMES, 0] >= t:
            x[6:10] = Z[j % FRAMES, 3:]
            break
    for j in range(FRAMES):
        Z[j, 3:] = x[6:10]


@numba.njit(cache=True)
def _not_its_own(x, a0, a1, was, s):
    """Whether the ball goes as none does by itself: it would take a pull no place has, with the level, the drag and the gain as they `was` at the oldest of
    its last frames (what they have changed by since then, under the tilt's pull a, may be the hand's too)."""
    n, gain, drag = math.sqrt(x[2] * x[2] + x[3] * x[3] + SLOW * SLOW), x[9] - was[6], x[8] - was[5]
    ex, ey = x[4] - was[3] + gain * a0 - drag * x[2] / n, x[5] - was[4] + gain * a1 - drag * x[3] / n
    return ex * ex + ey * ey > (PULL_SD * s.uneven) ** 2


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
    if _not_its_own(x, a0, a1, was, s):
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
        x[0], x[1], x[2], x[3] = px, py, 0.0, 0.0
        _unlearns(x, m, Z, t - STILL_S)  # (it stood all that time)
        zx, zy, most = -(1 + x[9]) * a0, -(1 + x[9]) * a1, PULL_SD * s.uneven
        if (zx - x[6]) ** 2 + (zy - x[7]) ** 2 > most * most:  # held by something else
            _forget_side(x, P, s, False)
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
def seen(x, P, m, Z, A, at, t, said, z0, z1, blur, now, previous, s, reacquired):
    """A frame exposed at t (`frame`; at `said` by the camera, see BallKF._taken): x and P from their instant `at` to it by the inputs A (`on`), corrected by it;
    and on to the end of A, into `now`. Whether `now` is a ball just hit (`_hit`)."""
    a0, a1 = A[0, 2], A[0, 3]
    for i in range(len(A)):
        if A[i, 0] >= t:
            break
        a0, a1 = A[i, 2], A[i, 3]
        dt = min(A[i, 1], t) - max(A[i, 0], at)
        if dt > 0 and m[LIES] == 0:
            step(x, P, a0, a1, dt, previous)
    R, kept = max(s.meas_mm * s.meas_mm, s.adapt_scale * s.adapt_scale * m[NOISE]) + blur, m[COUNT]
    frame(x, P, m, Z, t, z0, z1, R, blur, a0, a1, s)
    if reacquired:  # A hand can put a ball back in the same place with a different side down.
        _forget_side(x, P, s, m[LIES] > 0)
    now[:] = x
    hit = m[COUNT] == kept and _hit(x, P, m, Z, said, z0, z1, R, now, s)
    if hit or m[LIES] == 0:
        on(now, A, t, s)
    return hit
