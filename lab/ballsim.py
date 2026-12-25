"""The ball of plant/rolling.py on a plate that is only a slope, in numba: mm, s. For quick comparisons of laws; the judge is the full simulator."""
import math
import numba
import numpy as np
from hw.ball import Ball
from plant import rolling
from plant.rolling import EL, FK, FS, GIVES, LAID, ONCE_S, RELIEF, ROW, W, WAY, constants

AGE_S, AGE_DECADES = 0.036, 4.1  # (plant/rolling.py's literals, aged = log10(1+lain/AGE_S)/AGE_DECADES)

G = 9806.65  # mm/s²
NG = len(GIVES)
# state: x y vx vy | R (9) | on | hold anchor (2) | age | give anchors (2 each)
NS = 4 + 9 + 1 + 2 + 1 + 2 * NG


def params(b: Ball, way: float = WAY) -> tuple[np.ndarray, np.ndarray]:
    c = constants(b)
    el = c[EL - FS : EL - FS + 2 * NG].copy()
    el[1::2] *= 1e3  # mm
    n, length = (int(c[rolling.STEEPS - FS]), c[rolling.STEEPS + 1 - FS] * 1e3) if hasattr(rolling, "STEEPS") else (0, 0.0)
    rest = c[RELIEF - FS :]
    cut = len(rest) - 4 * n
    w = rest[:cut].reshape(-1, ROW)
    waves = np.zeros((len(w) + n, 6))  # a wave: k (1/mm), phase, height (mm), 0; a steep place: its middle (mm), its slope / length, 0, its length (mm)
    waves[: len(w), :5] = w * [1e-3, 1e-3, 1e-3, 1.0, 1e3]
    if n:
        waves[len(w) :, :4] = rest[cut:].reshape(-1, 4) * [1e3, 1e3, 1e3, 1.0 / length]
        waves[len(w) :, 5] = length
    return np.array([b.k, b.radius * 1e3, c[0], c[1], 1.0, way * 1e3, *el]), waves  # (once=1: aged is min(1, lain/ONCE_S), as plant/rolling.py now has it)


def start(x, y, seed: int) -> np.ndarray:
    s = np.zeros(NS)
    s[0], s[1] = x, y
    q = np.random.default_rng([seed, 7]).normal(size=(3, 3))
    u, _ = np.linalg.qr(q)
    if np.linalg.det(u) < 0:
        u[:, 0] = -u[:, 0]
    s[4:13] = u.ravel()
    s[13] = 1.0
    s[14:16] = x, y
    s[16] = LAID
    s[17:] = np.tile([x, y], NG)
    return s


@numba.njit(cache=True)
def _slope(waves, p0, p1, p2):
    g0 = g1 = g2 = 0.0
    for i in range(len(waves)):
        if waves[i, 5] > 0:
            d0, d1, d2 = p0 - waves[i, 0], p1 - waves[i, 1], p2 - waves[i, 2]
            c = -waves[i, 3] * math.exp(0.5 - 0.5 * (d0 * d0 + d1 * d1 + d2 * d2) / waves[i, 5] ** 2)
            g0, g1, g2 = g0 + c * d0, g1 + c * d1, g2 + c * d2
        else:
            c = waves[i, 4] * math.sin(waves[i, 0] * p0 + waves[i, 1] * p1 + waves[i, 2] * p2 + waves[i, 3])
            g0, g1, g2 = g0 + c * waves[i, 0], g1 + c * waves[i, 1], g2 + c * waves[i, 2]
    return g0, g1, g2


@numba.njit(cache=True)
def step(s, P, waves, n0, n1, nn0, nn1, dt, m):
    """m substeps of dt s under the slope (n0, n1) (the plate's normal's tangential part: + pulls to +x, +y), whose second derivative is (nn0, nn1) 1/s²·mm."""
    k, r, fs, fk, once, way = P[0], P[1], P[2], P[3], P[4], P[5]
    gk = G / (1.0 + k)
    for _ in range(m):
        x, y, vx, vy = s[0], s[1], s[2], s[3]
        speed = math.sqrt(vx * vx + vy * vy)
        ax, ay = gk * n0 + nn0, gk * n1 + nn1
        given = 0.0
        for i in range(NG):
            f, L = P[6 + 2 * i], P[7 + 2 * i]
            if f == 0.0:
                continue
            given += f
            ex, ey = x - s[17 + 2 * i], y - s[18 + 2 * i]
            e = math.sqrt(ex * ex + ey * ey)
            if e > L:
                ex, ey = ex * L / e, ey * L / e
                s[17 + 2 * i], s[18 + 2 * i] = x - ex, y - ey
            ax, ay = ax - gk * f / L * ex, ay - gk * f / L * ey
        kin = gk * (fk - given)
        lain = s[16] + dt
        aged = min(1.0, math.log10(1.0 + lain / AGE_S) / AGE_DECADES)
        aged += once * (min(1.0, lain / ONCE_S) - aged)
        lim = kin + gk * (fs - fk) * aged
        ex, ey = x - s[14], y - s[15]
        e = math.sqrt(ex * ex + ey * ey)
        if W * W * e > lim:
            q = lim / (W * W * e)
            ex, ey = ex * q, ey * q
            s[14], s[15] = x - ex, y - ey
            s[16] /= 1.0 + e * (1.0 - q) / way
        else:
            s[16] += dt
        hx, hy = -W * W * ex - 2 * W * vx, -W * W * ey - 2 * W * vy
        mag = math.sqrt(hx * hx + hy * hy)
        if mag > lim:
            hx, hy = hx * lim / mag, hy * lim / mag
        ax, ay = ax + hx, ay + hy
        if len(waves):
            p0, p1, p2 = -r * s[10], -r * s[11], -r * s[12]  # the point it stands on, in its own frame: -r R^T z
            g0, g1, g2 = _slope(waves, p0, p1, p2)
            ax += gk * (s[4] * g0 + s[5] * g1 + s[6] * g2)
            ay += gk * (s[7] * g0 + s[8] * g1 + s[9] * g2)
        vx, vy = vx + ax * dt, vy + ay * dt
        s[0], s[1], s[2], s[3] = x + vx * dt, y + vy * dt, vx, vy
        # rolls: ω = z × v / r
        wx, wy = -vy / r * dt, vx / r * dt
        for j in range(3):
            a, b, c = s[4 + j], s[7 + j], s[10 + j]
            a2, b2, c2 = a + wy * c, b - wx * c, c + wx * b - wy * a
            s[4 + j], s[7 + j], s[10 + j] = a2, b2, c2
        if speed > 0:  # keep the rows of unit length and square (first order)
            for j in range(3):
                q = 0.0
                for i in range(3):
                    q += s[4 + 3 * j + i] ** 2
                q = 1.5 - 0.5 * q
                for i in range(3):
                    s[4 + 3 * j + i] *= q


@numba.njit(cache=True)
def relief(s, P, waves, dx, dy):
    """mm/s², the relief's pull where the ball is once it has rolled on by (dx, dy)."""
    gk, r = G / (1.0 + P[0]), P[1]
    R = s[4:13].copy()
    m = max(1, int(math.sqrt(dx * dx + dy * dy) / 0.2))
    wx, wy = -dy / r / m, dx / r / m
    for _ in range(m):
        for j in range(3):
            a, b, c = R[j], R[3 + j], R[6 + j]
            a2, b2, c2 = a + wy * c, b - wx * c, c + wx * b - wy * a
            R[j], R[3 + j], R[6 + j] = a2, b2, c2
    p0, p1, p2 = -r * R[6], -r * R[7], -r * R[8]
    g0, g1, g2 = _slope(waves, p0, p1, p2)
    return gk * (R[0] * g0 + R[1] * g1 + R[2] * g2), gk * (R[3] * g0 + R[4] * g1 + R[5] * g2)
