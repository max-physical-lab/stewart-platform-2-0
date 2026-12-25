"""A filter that knows what rolls: the plate's pull, the pull of the place the ball stands on (it changes with the way rolled, not with time), the drag along the way; and a ball that lies, which says nothing of the pull.
State: p (2) v (2) g (2: the pull here) d (2: its mean, the plate's level) f (the drag) c (what the plate's pull is more than believed, a share) J (3: xx xy yy, how the pull changes along the way)."""
import math
from dataclasses import astuple, dataclass
import numba
import numpy as np
N = 13
M = 64  # frames kept


@dataclass(frozen=True)
class RollSpec:
    meas: float = 0.3  # mm
    accel: float = 30.0
    sg: float = 350.0  # mm/s²: how the pull varies from place to place
    ell: float = 5.0  # mm: over this way
    qt: float = 50.0  # mm/s² a √s besides
    d0: float = 120.0
    f0: float = 120.0
    sf: float = 250.0
    sc: float = 0.1
    vs: float = 8.0  # mm/s: slower than this the drag's direction is not known
    win: float = 0.1  # s: lies: the frames of this long
    vlie: float = 8.0  # mm/s: show no more speed than this
    slie: float = 25.0  # mm/s, and the filter's
    out: float = 0.8  # mm: rolls: this far from where it lay
    hold: float = 1e9  # × f: holds up to
    gup: float = 100.0  # mm/s²: the pull of a ball let go may be this far from the one it had
    qf: float = 10.0  # mm/s² a √s, the drag
    qd: float = 5.0
    adapt: float = 0.02
    scale: float = 1.5
    says: float = 0.8  # × f: a ball that has come to lie says that nothing pulls it, within this (0: it says nothing)
    lam: float = 0.4  # 1/mm: √3 / the way over which the pull changes (0: no slope of it is followed)
    wcr: float = 0.25  # s: a ball that lies is after all creeping if over this long
    vcr: float = 3.0  # mm/s: it goes this fast (0: not looked at)
    rcr: float = 0.4  # × f: what then pulls it is the drag, within this
    creep: float = 0.5  # (pf) mm a √s: a ball that lies gives
    n: float = 0.0  # (pf) samples; 0: none, the Kalman filter
    sm: float = 0.15  # (pf) mm
    net: float = 0.0  # × f: a ball said to be pulled by more than this turns round, it does not lie (0: not asked)
    sgn: float = 0.0  # mm: sg is learnt over about this much rolling (0: it stays)
    nsd: float = 2.0
    win2: float = 0.2
    fsd: float = 0.0
    vl2: float = 8.0
    ekf: float = 0.0  # 1: what a ball that comes to lie, or creeps, says is a measurement like any other


@numba.njit(cache=True)
def prop(x, P, a0, a1, dt, S, full):
    """x (and P where `full`) a step on."""
    accel, sg, ell, qt, vs = S[1], S[2], S[3], S[4], S[9]
    vx, vy = x[2], x[3]
    s2 = vx * vx + vy * vy
    s = math.sqrt(s2)
    q = math.sqrt(s2 + vs * vs)
    ux, uy = vx / q, vy / q
    f = x[8]
    c = 1.0 + x[9]
    ax, ay = c * a0 + x[4] - f * ux, c * a1 + x[5] - f * uy
    th = s / ell
    if full:
        F = np.eye(N)
        F[0, 2] = F[1, 3] = dt
        k = f / q
        F[2, 2] -= k * (1 - ux * ux) * dt
        F[2, 3] = k * ux * uy * dt
        F[3, 2] = F[2, 3]
        F[3, 3] -= k * (1 - uy * uy) * dt
        F[2, 4] = F[3, 5] = dt
        F[2, 8], F[3, 8] = -ux * dt, -uy * dt
        F[2, 9], F[3, 9] = a0 * dt, a1 * dt
        lam = S[21]
        if lam > 0:
            F[4, 2] = x[10] * dt; F[4, 3] = x[11] * dt; F[5, 2] = x[11] * dt; F[5, 3] = x[12] * dt
            F[4, 10] = vx * dt; F[4, 11] = vy * dt; F[5, 11] = vx * dt; F[5, 12] = vy * dt
            l2 = lam * lam * dt
            F[10, 4] = -l2 * vx; F[10, 6] = l2 * vx
            F[12, 5] = -l2 * vy; F[12, 7] = l2 * vy
            F[11, 4] = -l2 * vy / 2; F[11, 6] = l2 * vy / 2; F[11, 5] = -l2 * vx / 2; F[11, 7] = l2 * vx / 2
            F[10, 10] = F[11, 11] = F[12, 12] = 1 - 2 * lam * s * dt
        else:
            F[4, 4] = F[5, 5] = 1 - th * dt
            F[4, 6] = F[5, 7] = th * dt
        P[:] = F @ P @ F.T
        qv = accel * accel * dt
        qg = ((2 * sg * sg * th if lam == 0 else 0.0) + qt * qt * s / 100) * dt
        if lam > 0:
            qj = 4 * lam**3 * sg * sg * s * dt
            P[10, 10] += qj; P[11, 11] += qj / 2; P[12, 12] += qj
            if S[29] > 0:
                e2 = ((x[4] - x[6]) ** 2 + P[4, 4] + P[6, 6] - 2 * P[4, 6] + (x[5] - x[7]) ** 2 + P[5, 5] + P[7, 7] - 2 * P[5, 7]) / 2
                S[2] = math.sqrt(sg * sg + min(1.0, s * dt / S[29]) * (e2 - sg * sg))
        for i in range(2):
            P[2 + i, 2 + i] += qv
            P[4 + i, 4 + i] += qg
            P[6 + i, 6 + i] += S[17] ** 2 * dt
        P[8, 8] += S[16] ** 2 * dt
    x[0] += vx * dt + ax * dt * dt / 2
    x[1] += vy * dt + ay * dt * dt / 2
    # a ball the drag alone slows does not turn back by it
    nx, ny = vx + ax * dt, vy + ay * dt
    x[2], x[3] = nx, ny
    lam = S[21]
    if lam > 0:
        gx, gy = x[4], x[5]
        l2, r = lam * lam * dt, 1 - 2 * lam * s * dt
        x[4] += (x[10] * vx + x[11] * vy) * dt
        x[5] += (x[11] * vx + x[12] * vy) * dt
        ex, ey = gx - x[6], gy - x[7]
        x[10] = x[10] * r - l2 * ex * vx
        x[12] = x[12] * r - l2 * ey * vy
        x[11] = x[11] * r - l2 * (ex * vy + ey * vx) / 2
    else:
        x[4] += -th * (x[4] - x[6]) * dt
        x[5] += -th * (x[5] - x[7]) * dt


@numba.njit(cache=True)
def fix(x, P, z0, z1, R):
    for i in range(2):
        z = z0 if i == 0 else z1
        S = P[i, i] + R
        K = P[:, i] / S
        x += K * (z - x[i])
        P -= np.outer(K, P[i].copy())


@numba.njit(cache=True)
def tell(x, P, i, z, R):
    """x[i] alone is told that it is z, within sqrt(R) (the others stay: Schmidt's filter)."""
    K = P[i, i] / (P[i, i] + R)
    x[i] += K * (z - x[i])
    d = P[i, i]
    for h in range(N):
        P[i, h] *= 1 - K
        P[h, i] *= 1 - K
    P[i, i] = d * (1 - K)


@numba.njit(cache=True)
def slope(B, n, t, win):
    """(px, py, vx, vy, frames) of the line through the frames of the last `win` s, at t."""
    s0 = s1 = s2 = 0.0
    x0 = x1 = y0 = y1 = 0.0
    m = 0
    for j in range(max(0, n - M), n):
        b = B[j % M]
        d = b[0] - t
        if d < -win:
            continue
        s0 += 1; s1 += d; s2 += d * d
        x0 += b[1]; x1 += d * b[1]; y0 += b[2]; y1 += d * b[2]
        m += 1
    D = s0 * s2 - s1 * s1
    if m < 3 or D <= 0:
        return 0.0, 0.0, 1e9, 1e9, m
    return (s2 * x0 - s1 * x1) / D, (s2 * y0 - s1 * y1) / D, (s0 * x1 - s1 * x0) / D, (s0 * y1 - s1 * y0) / D, m


@numba.njit(cache=True)
def creeps(x, P, H, B, n, t, a0, a1, sig, R, S):
    """A ball said to lie that goes on slowly after all: it rolls, and what pulls it is the drag."""
    px, py, vx, vy, m = slope(B, n + 1, t, S[22])
    v = math.hypot(vx, vy)
    if m < 0.6 * S[22] * 110 or v < S[23] + 3 * sig * 3.5 / math.sqrt(m) / S[22]:
        return False
    H[0] = 0
    x[0], x[1], x[2], x[3] = px, py, vx, vy
    for i in range(4):
        for j in range(N):
            P[i, j] = P[j, i] = 0.0
    for i in range(2):
        P[i, i] = R / m * 4
        P[2 + i, 2 + i] = 5.0**2
        Rg = (S[24] * x[8]) ** 2 + 25.0
        K = P[4 + i, 4 + i] / (P[4 + i, 4 + i] + Rg)
        z = -(1 + x[9]) * (a0 if i == 0 else a1) + x[8] * (vx if i == 0 else vy) / v
        if S[34] > 0:
            tell(x, P, 4 + i, z, Rg)
            continue
        x[4 + i] += K * (z - x[4 + i])
        for h in range(N):
            P[4 + i, h] *= math.sqrt(1 - K)
            P[h, 4 + i] *= math.sqrt(1 - K)
    return True


# the rest of the state: H = [lies, x, y held, r (noise mm²), n frames, since]
@numba.njit(cache=True)
def begin(x, P, H, z0, z1, S):
    x[:] = 0
    x[0], x[1], x[8] = z0, z1, S[6]
    P[:] = 0
    for i in range(2):
        P[i, i], P[2 + i, 2 + i], P[4 + i, 4 + i], P[6 + i, 6 + i] = S[0] ** 2, 300.0**2, S[2] ** 2 + S[5] ** 2, S[5] ** 2
        P[4 + i, 6 + i] = P[6 + i, 4 + i] = S[5] ** 2
    P[8, 8], P[9, 9] = S[7] ** 2, S[8] ** 2
    if S[21] > 0:
        q = (S[21] * S[2]) ** 2
        P[10, 10], P[11, 11], P[12, 12] = q, q / 2, q
    H[0] = 0


@numba.njit(cache=True)
def scatter(H, B, t, z0, z1, S):
    """The frame kept, and the noise the frames show (H[3])."""
    n = int(H[4])
    B[n % M, 0], B[n % M, 1], B[n % M, 2] = t, z0, z1
    # noise: a frame against the parabola of the three before
    if n >= 3:
        b0, b1, b2 = B[(n - 3) % M], B[(n - 2) % M], B[(n - 1) % M]
        if t - b0[0] < 0.06 and t > b2[0] > b1[0] > b0[0]:
            w0 = (t - b1[0]) * (t - b2[0]) / ((b0[0] - b1[0]) * (b0[0] - b2[0]))
            w1 = (t - b0[0]) * (t - b2[0]) / ((b1[0] - b0[0]) * (b1[0] - b2[0]))
            w2 = (t - b0[0]) * (t - b1[0]) / ((b2[0] - b0[0]) * (b2[0] - b1[0]))
            e = (z0 - w0 * b0[1] - w1 * b1[1] - w2 * b2[1]) ** 2 + (z1 - w0 * b0[2] - w1 * b1[2] - w2 * b2[2]) ** 2
            e = e / 2 / (1 + w0 * w0 + w1 * w1 + w2 * w2)
            H[3] += S[18] * (min(e, 4 * max(H[3], 0.0025)) - H[3])
    H[4] = n + 1
    return n


@numba.njit(cache=True)
def frame(x, P, H, B, t, z0, z1, a0, a1, S):
    """A frame of the instant the state is at; a: the plate's pull then."""
    n = scatter(H, B, t, z0, z1, S)
    sig = math.sqrt(H[3])
    R = max(S[0] ** 2, S[19] ** 2 * H[3])
    if H[0] > 0:  # lies
        d = math.hypot(z0 - H[1], z1 - H[2])
        px, py, vx, vy, m = slope(B, n + 1, t, 0.05)
        far = max(S[13], 4 * sig)
        if d > far and m >= 3 and math.hypot(px - H[1], py - H[2]) > 0.7 * far:
            H[0] = 0
            x[0], x[1], x[2], x[3] = px, py, vx, vy
            for i in range(4):
                for j in range(N):
                    P[i, j] = P[j, i] = 0.0
            sv = max(15.0, 3.5 * sig / 0.05)
            for i in range(2):
                P[i, i] = R / max(m, 1) * 4
                P[2 + i, 2 + i] = sv * sv
                P[4 + i, 4 + i] += S[15] ** 2
        elif S[23] > 0 and t - H[5] > S[22] * 0.6 and creeps(x, P, H, B, n, t, a0, a1, sig, R, S):
            pass
        else:
            g = 0.05
            H[1] += g * (z0 - H[1])
            H[2] += g * (z1 - H[2])
            x[0], x[1], x[2], x[3] = H[1], H[2], 0.0, 0.0
        return
    fix(x, P, z0, z1, R)
    x[8] = min(max(x[8], 0.0), 1000.0)
    x[9] = min(max(x[9], -0.3), 0.3)
    if math.hypot(x[2], x[3]) < S[12]:
        win, vl = S[10], S[11]
        if S[28] > 0:
            net = math.hypot((1 + x[9]) * a0 + x[4], (1 + x[9]) * a1 + x[5])
            sd = math.sqrt((P[4, 4] + P[5, 5]) / 2)
            if net > S[28] * x[8] + S[30] * sd or S[28] * x[8] < S[32] * sd:
                win, vl = S[31], S[33]
                px, py, vx, vy, m = slope(B, n + 1, t, win / 2)
                if math.hypot(vx, vy) > vl + 1.5 * sig * 3.5 / math.sqrt(max(m, 1)) / win * 2:
                    return
        px, py, vx, vy, m = slope(B, n + 1, t, win)
        if m >= 0.6 * win * 110 and math.hypot(vx, vy) < vl + 1.5 * sig * 3.5 / math.sqrt(m) / win:
            H[0], H[1], H[2] = 1.0, z0 * 0, 0
            # where it is: the frames' mean
            H[1], H[2] = px - vx * win / 2, py - vy * win / 2
            H[5] = t
            if S[20] > 0:
                R = (S[20] * x[8]) ** 2 + 25.0
                for i in range(2):
                    K = P[4 + i, 4 + i] / (P[4 + i, 4 + i] + R)
                    z = -(1 + x[9]) * (a0 if i == 0 else a1)
                    if S[34] > 0:
                        tell(x, P, 4 + i, z, R)
                        continue
                    x[4 + i] += K * (z - x[4 + i])
                    for h in range(N):
                        P[4 + i, h] *= math.sqrt(1 - K)
                        P[h, 4 + i] *= math.sqrt(1 - K)
            x[0], x[1], x[2], x[3] = H[1], H[2], 0.0, 0.0


@numba.njit(cache=True)
def lying(x, a0, a1, S):
    """The pull of a ball that lies is what lets it lie."""
    ex, ey = (1 + x[9]) * a0 + x[4], (1 + x[9]) * a1 + x[5]
    e, lim = math.hypot(ex, ey), S[14] * x[8]
    if e > lim:
        q = 1 - lim / e
        x[4] -= q * ex
        x[5] -= q * ey


@numba.njit(cache=True)
def fly(T, A, FT, FZ, FI, S, every, out):
    """Over a tape: ticks T (n), inputs A (n, 2) (A[i] held over the step that ends at T[i]), frames of exposure FT, place FZ, seen at tick FI. -> rows of [x…, lies] each `every` ticks."""
    x, P, H, B = np.zeros(N), np.zeros((N, N)), np.zeros(6), np.zeros((M, 3))
    H[3] = 0.04
    have = False
    now = np.zeros(N)
    lies = 0.0
    ta, ia = 0.0, 0  # the state's time, and the first tick after it
    j = 0
    for i in range(len(T)):
        if have:
            dt = T[i] - T[i - 1]
            if lies > 0:
                lying(now, A[i, 0], A[i, 1], S)
            else:
                prop(now, P, A[i, 0], A[i, 1], dt, S, False)
        new = False
        while j < len(FT) and FI[j] <= i:
            t = FT[j]
            if not have:
                begin(x, P, H, FZ[j, 0], FZ[j, 1], S)
                have, ta = True, t
                while ia < len(T) and T[ia] <= ta:
                    ia += 1
                B[0, 0], B[0, 1], B[0, 2] = t, FZ[j, 0], FZ[j, 1]
                H[4] = 1
                new = True
            elif t > ta:
                k = ia
                while ta < t:
                    k = min(ia, i)
                    e = min(T[k], t) if k <= i else t
                    if e <= ta:
                        e = t
                    if H[0] > 0:
                        lying(x, A[k, 0], A[k, 1], S)
                    else:
                        prop(x, P, A[k, 0], A[k, 1], e - ta, S, True)
                    ta = e
                    if ia <= i and T[ia] <= ta:
                        ia += 1
                frame(x, P, H, B, t, FZ[j, 0], FZ[j, 1], A[k, 0], A[k, 1], S)
                new = True
            j += 1
        if new:
            now[:] = x
            lies = H[0]
            tt = ta
            for k in range(ia, i + 1):
                if lies > 0:
                    lying(now, A[k, 0], A[k, 1], S)
                else:
                    prop(now, P, A[k, 0], A[k, 1], T[k] - tt, S, False)
                tt = T[k]
        if i % every == 0:
            for h in range(N):
                out[i // every, h] = now[h] if have else np.nan
            out[i // every, N] = lies


def spec(**o):
    return np.array(astuple(RollSpec(**o)), float)
