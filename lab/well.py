"""LAB. The balance loop, linear, round a ball that a spring holds: v' = a - kappa x (kappa 0: free, large: stuck). One axis. Filter, law, shaper, engine filter,
drives and camera delay as on REAL. The largest growth rate (1/s) and its frequency against sqrt(kappa)/2pi. python lab/well.py"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from control.balancer import ControlSpec, gains
from control.estimator import KFSpec

DT, FR = 0.001, 8  # s; ticks a camera frame (125 Hz)

def kf_gain(s, dt=DT, r=None):
    F = np.array([[1, dt, dt * dt / 2], [0, 1, dt], [0, 0, 1.0]]); g = np.array([dt * dt / 2, dt, 0])
    Q = s.accel**2 * np.outer(g, g) / dt + np.diag([0, 0, s.bias_walk**2 * dt]); R = s.meas_mm**2 if r is None else r
    P = np.diag([1.0, 1e4, 1e5])
    for _ in range(4000):
        for _ in range(FR): P = F @ P @ F.T + Q
        L = P[:, 0] / (P[0, 0] + R); P = P - np.outer(L, P[0])
    return F, g, L

def monodromy(kappa, omega, spec=ControlSpec(), kf=KFSpec(), cam=0.025, eng=135.0, drive=0.0075, lag=0.0054, damp=0.0, at_rest=False, law=None, k_dead=1.0, tau_b=0.0):
    """Lifted one-camera-frame map. State: x v | a x1 | engine | drive | input's history (told, lagged) | filter at the exposure (x v b) | bb."""
    K = gains(spec, omega) if law is None else law
    F, g, L = kf_gain(kf); N = int(round(cam / DT)); D = int(round(drive / DT))
    n = 2 + 2 + 1 + D + 1 + (N + FR) + (N + 1) + 3 + 1
    X = np.eye(n)
    ix, iv, ia, i1, ie = 0, 1, 2, 3, 4; dr = 5; il = dr + D; hi = il + 1; hx = hi + N + FR; kfx = hx + N + 1; ib = kfx + 3
    ab = np.zeros((1, n))
    age = [N]  # ticks since the exposure the filter stands at
    for tick in range(FR):
        # estimate now: the filter's state run on over the inputs since
        if tick == 0:  # a frame arrives, exposed N ticks ago
            s = X[kfx:kfx + 3].copy()  # at the last exposure, N + FR ticks ago
            for j in range(FR): s = F @ s + np.outer(g, X[hi + N + FR - 1 - j])
            s = s + np.outer(L, X[hx + N] - s[0]); X[kfx:kfx + 3] = s
        s = X[kfx:kfx + 3].copy(); m = N + tick
        for j in range(m): s = F @ s + np.outer(g, X[hi + m - 1 - j])
        b = s[2]
        X[ib] = X[ib] + (b - X[ib]) * (min(1.0, DT / tau_b) if tau_b > 0 else 1.0); bb = X[ib]
        e = s[0] * k_dead
        u = -bb - (K[0] * e + K[1] * s[1] + K[2] * (X[i1] + bb) + K[3] * (X[ia] + bb))
        x1 = X[i1] + omega * DT * (u - X[i1]); a = X[ia] + omega * DT * (x1 - X[ia]); X[i1], X[ia] = x1, a
        X[ie] = X[ie] + (1 - np.exp(-DT * eng)) * (a - X[ie])
        plate = X[dr + D - 1].copy(); X[dr + 1:dr + D] = X[dr:dr + D - 1].copy(); X[dr] = X[ie]
        lagged = X[il] + (1 - np.exp(-DT / lag)) * (a - X[il]); X[il] = lagged
        X[hi + 1:hi + N + FR] = X[hi:hi + N + FR - 1].copy(); X[hi] = lagged
        acc = plate - kappa * X[ix] - damp * X[iv]
        X[iv] = X[iv] + DT * acc; X[ix] = X[ix] + DT * X[iv]
        X[hx + 1:hx + N + 1] = X[hx:hx + N].copy(); X[hx] = X[ix]
    return X

def worst(M):
    w = np.linalg.eigvals(M); w = w[np.abs(w) > 1e-9]; s = np.log(w) / (FR * DT); s = s[np.abs(s.imag) < 2 * np.pi * 40]
    o = s[np.abs(s.imag) > 2 * np.pi * .5]; k = o[o.real.argmax()]
    return k.real, abs(k.imag) / 2 / np.pi

if __name__ == "__main__":
    hz = [0, .5, .8, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4, 6, 10]
    print("ball alone in its well, Hz ", "".join(f"{h:>12}" for h in hz))
    def row(name, **kw):
        print(f"{name:28s}", "".join("  {:+5.1f}@{:.1f}".format(*worst(monodromy((2 * np.pi * h) ** 2, **kw))) for h in hz), flush=True)
    for w in (18.5, 31.5):
        row(f"omega {w}", omega=w)
        for bw in (250.0, 125.0, 60.0): row(f"omega {w} bias_walk {bw:.0f}", omega=w, kf=KFSpec(bias_walk=bw))
        row(f"omega {w} e off", omega=w, k_dead=0.0)
        row(f"omega {w} camera 0 ms", omega=w, cam=0.001)
