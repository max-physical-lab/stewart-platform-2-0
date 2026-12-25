"""The same model of a ball, by samples: each rolls, stops and lies as a ball does. What a filter can know at best, near enough.
A sample: p 0,1 v 2,3 g 4,5 J 6,7,8 d 9,10 f 11 hold 12 logw 13"""
import math
import numba
import numpy as np
NP = 14


@numba.njit(cache=True)
def seed(n):
    np.random.seed(n)


@numba.njit(cache=True)
def begin(X, z0, z1, S):
    for i in range(len(X)):
        q = X[i]
        q[0], q[1] = z0 + 0.3 * np.random.randn(), z1 + 0.3 * np.random.randn()
        if i % 2:
            q[2], q[3] = 20 * np.random.randn(), 20 * np.random.randn()
        else:
            q[2] = q[3] = 0.0
        q[9], q[10] = S[5] * np.random.randn(), S[5] * np.random.randn()
        q[4], q[5] = q[9] + S[2] * np.random.randn(), q[10] + S[2] * np.random.randn()
        j = S[21] * S[2]
        q[6], q[7], q[8] = j * np.random.randn(), 0.7 * j * np.random.randn(), j * np.random.randn()
        q[11] = S[6] * math.exp(0.6 * np.random.randn())
        q[12] = q[11] * (1.0 + 1.5 * np.random.random())
        q[13] = 0.0


@numba.njit(cache=True)
def prop(X, a0, a1, dt, S):
    lam = S[21]
    for i in range(len(X)):
        q = X[i]
        nx, ny = a0 + q[4], a1 + q[5]
        vx, vy = q[2], q[3]
        if vx == 0.0 and vy == 0.0:
            e = math.sqrt(nx * nx + ny * ny)
            if e > q[12]:
                r = (1 - q[11] / e) * dt
                q[2], q[3] = nx * r, ny * r
            continue
        s = math.sqrt(vx * vx + vy * vy)
        f = q[11] / s
        wx, wy = vx + (nx - f * vx) * dt, vy + (ny - f * vy) * dt
        if wx * vx + wy * vy <= 0:
            e = math.sqrt(nx * nx + ny * ny)
            if e <= q[11]:
                q[2] = q[3] = 0.0
                continue
            r = (1 - q[11] / e) * dt
            wx, wy = nx * r, ny * r
        q[2], q[3] = wx, wy
        dx, dy = (vx + wx) * dt / 2, (vy + wy) * dt / 2
        q[0] += dx
        q[1] += dy
        ds = math.sqrt(dx * dx + dy * dy)
        gx, gy = q[4] - q[9], q[5] - q[10]
        q[4] += q[6] * dx + q[7] * dy
        q[5] += q[7] * dx + q[8] * dy
        k = 1 - 2 * lam * ds
        l2 = lam * lam
        q[6] = q[6] * k - l2 * gx * dx
        q[8] = q[8] * k - l2 * gy * dy
        q[7] = q[7] * k - l2 * (gx * dy + gy * dx) / 2


@numba.njit(cache=True)
def noise(X, dt, S):
    """What the model does not know, over dt s."""
    qj = math.sqrt(4 * S[21] ** 3) * S[2]
    for i in range(len(X)):
        q = X[i]
        s = math.sqrt(q[2] * q[2] + q[3] * q[3])
        if s > 0:
            r = qj * math.sqrt(s * dt)
            q[6] += r * np.random.randn()
            q[7] += 0.7 * r * np.random.randn()
            q[8] += r * np.random.randn()
            r = S[1] * math.sqrt(dt)
            q[2] += r * np.random.randn()
            q[3] += r * np.random.randn()
        else:
            r = S[25] * math.sqrt(dt)
            q[0] += r * np.random.randn()
            q[1] += r * np.random.randn()
        r = math.sqrt(dt)
        q[11] *= math.exp(0.05 * r * np.random.randn())
        q[12] = max(q[11], q[12] * math.exp(0.1 * r * np.random.randn()))
        q[9] += S[17] * r * np.random.randn()
        q[10] += S[17] * r * np.random.randn()


@numba.njit(cache=True)
def weigh(X, Y, z0, z1, R):
    """The samples by how near the frame they are, drawn again where few carry the weight. Y: room for them."""
    n = len(X)
    best = -1e300
    for i in range(n):
        q = X[i]
        e = (q[0] - z0) ** 2 + (q[1] - z1) ** 2
        q[13] -= 2.5 * math.log(1 + e / (4 * R))  # (Student: a frame far off kills none for good)
        best = max(best, q[13])
    s = s2 = 0.0
    for i in range(n):
        X[i, 13] -= best
        w = math.exp(X[i, 13])
        s += w
        s2 += w * w
    if s * s / s2 < n / 2:
        u, c, j = np.random.random() / n, 0.0, -1
        for i in range(n):
            while c <= u + i / n and j < n - 1:
                j += 1
                c += math.exp(X[j, 13]) / s
            Y[i] = X[j]
            Y[i, 13] = 0.0
        X[:] = Y


@numba.njit(cache=True)
def mean(X, x, b):
    """x: p v g d f; b: the pull less the drag along the way -> the share that lies"""
    x[:9] = 0
    b[:] = 0
    lies = tot = 0.0
    for i in range(len(X)):
        q = X[i]
        w = math.exp(q[13])
        tot += w
        for k in range(6):
            x[k] += w * q[k]
        x[6] += w * q[9]; x[7] += w * q[10]; x[8] += w * q[11]
        s = math.sqrt(q[2] * q[2] + q[3] * q[3])
        if s > 0:
            b[0] += w * q[11] * q[2] / s
            b[1] += w * q[11] * q[3] / s
        else:
            lies += w
    x[:9] /= tot
    b[0], b[1] = x[4] - b[0] / tot, x[5] - b[1] / tot
    return lies / tot
