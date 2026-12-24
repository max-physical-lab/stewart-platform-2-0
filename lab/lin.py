"""The loop, linear, one axis: ball in a dip of stiffness k (1/s²), the plate's shaper and delay, the filter on late frames, the law. Its eigenvalues."""
import sys
sys.path.insert(0, ".")
import numpy as np
from scipy.linalg import expm, solve_discrete_are
from control.balancer import ControlSpec, gains
OM = 18.56
H = 1 / 120  # s: a frame, and the step


def loop(k, accel=30.0, walk=500.0, meas=0.6, e=4.0, v=100.0, u=100.0, late=0.025, plate=0.010, tb=0.0, cb=1.0, damp=0.0, K=None):
    """closed loop matrix. State: p v | x1 a | delay line of a (n) | p̂ v̂ b̂ (at now) | bf (bias low-passed by tb) | line of p (m)"""
    K = gains(ControlSpec(e=e, v=v, u=u), OM) if K is None else K
    m, n = max(1, round(late / H)), max(1, round(plate / H))
    F = np.array([[1, H, H * H / 2], [0, 1, H], [0, 0, 1.0]])
    G = np.array([H * H / 2, H, 0])
    Q = accel**2 * np.outer(G, G) / H + np.diag([0, 0, walk**2 * H])
    P = solve_discrete_are(F.T, np.array([[1.0], [0], [0]]), Q, np.array([[meas**2]]))
    L = P[:, 0] / (P[0, 0] + meas**2)
    # state: p v x1 a | line of a (n + m) | the filter's state at the last exposure, corrected (3) | bf | line of p (m)
    N = 4 + n + m + 3 + 1 + m
    ip, iv, ix, ia, il = 0, 1, 2, 3, 4
    ih, ibf, iq = il + n + m, il + n + m + 3, il + n + m + 4
    A = np.zeros((N, N))
    c = expm(np.array([[0, 1, 0], [-k, -damp, 1], [0, 0, 0]]) * H)
    al = il + n - 1  # the a that acts on the ball now
    A[ip, [ip, iv, al]], A[iv, [ip, iv, al]] = c[0], c[1]
    # the estimate now, as rows on the state: F^m x_f + sum F^i G a
    E = np.zeros((3, N))
    E[:, ih : ih + 3] = np.linalg.matrix_power(F, m)
    for i in range(m):  # a that acted i+1 steps ago
        E[:, al + 1 + i] += np.linalg.matrix_power(F, i) @ G
    kb = 1 + K[2] + K[3]
    U = -K[0] * E[0] - K[1] * E[1]
    U[ix] -= K[2]
    U[ia] -= K[3]
    if tb > 0:
        g = 1 - np.exp(-H / tb)
        A[ibf] = g * E[2]
        A[ibf, ibf] += 1 - g
        U[ibf] -= kb * cb
    else:
        U -= kb * cb * E[2]
    s = expm(np.array([[-OM, 0, OM], [OM, -OM, 0], [0, 0, 0]]) * H)
    A[ix] = s[0, 2] * U
    A[ix, ix] += s[0, 0]
    A[ia] = s[1, 2] * U
    A[ia, ix] += s[1, 0]
    A[ia, ia] += s[1, 1]
    A[il, ia] = 1
    for i in range(1, n + m):
        A[il + i, il + i - 1] = 1
    # the filter goes on by a step to the next exposure (now - m + 1) and is corrected by the frame of it, p of m-1 steps ago
    M = F - np.outer(L, F[0])
    A[ih : ih + 3, ih : ih + 3] = M
    A[ih : ih + 3, al + m] += (np.eye(3) - np.outer(L, [1, 0, 0])) @ G
    if m == 1:
        A[ih : ih + 3] += np.outer(L, A[ip])
    else:
        A[ih : ih + 3, iq + m - 2] += L
    A[iq, ip] = 1
    for i in range(1, m):
        A[iq + i, iq + i - 1] = 1
    return A


def modes(A):
    z = np.linalg.eigvals(A)
    z = z[np.abs(z) > 1e-6]
    s = np.log(z.astype(complex)) / H
    s = s[(s.imag >= 0) & (np.abs(s.imag) < 60)]
    return s[np.argsort(-s.real)]


if __name__ == "__main__":
    import sys
    sets = {"main": {}, "quiet(accel120,walk30)": dict(accel=120, walk=30), "walk250": dict(walk=250), "walk100": dict(walk=100), "walk30": dict(walk=30), "accel120": dict(accel=120),
            "tb.2": dict(tb=.2), "tb1": dict(tb=1.0), "tb1,accel120": dict(tb=1.0, accel=120), "v50": dict(v=50.0), "v50,tb1": dict(v=50.0, tb=1.0), "e10,tb1": dict(e=10., tb=1.0), "e10,v50,tb1,accel120": dict(e=10., v=50., tb=1.0, accel=120)}
    print(f"{'':24s}" + "".join(f"{k:>16d}" for k in (-40, -20, 0, 20, 42, 70, 110)))
    for n, o in sets.items():
        row = []
        for k in (-40, -20, 0, 20, 42, 70, 110):
            s = modes(loop(k, **o))[0]
            row.append(f"{s.real:7.2f}±{s.imag/2/np.pi:5.2f}Hz")
        print(f"{n:24s}" + "".join(f"{r:>16s}" for r in row))
