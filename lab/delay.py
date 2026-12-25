"""LAB. Which part of the loop's delay makes the ball on a spring unstable: one part at a time. python lab/delay.py
As lab/well.py, with the parts apart: camera (exposure to the host), the host's tick (120 Hz, asleep up to a period), the law's shaper, the daemon's filter
(critically damped, 135 rad/s), the drives. A lifted map over one frame (8 ms)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from control.balancer import ControlSpec, gains
from control.estimator import KFSpec
from lab.well import DT, FR, kf_gain

def loop(kappa, omega=31.5, spec=ControlSpec(), kf=KFSpec(), cam=25, wait=4, eng=135.0, drive=7, lag=0.0054, hold=8, K=None, r=None, damp=0.0, noise=None, give_map=False):
    K = gains(spec, omega) if K is None else K
    F, g, L = kf_gain(kf, r=r); N = cam; D = max(drive, 1)
    M = N + FR + wait + 1
    n = 2 + 2 + 2 + D + 1 + M + (N + 1) + 3 + 1  # (the last: this frame's noise)
    rates = []
    X = np.eye(n); ix, iv, ia, i1, ie, iw = range(6); dr = 6; il = dr + D; hi = il + 1; hx = hi + M; kfx = hx + N + 1
    since = N + 0  # ticks from the filter's exposure to now, at the frame's arrival
    H = hold * DT
    for tick in range(FR):
        if tick == 0:
            s = X[kfx:kfx + 3].copy()
            for j in range(FR): s = F @ s + np.outer(g, X[hi + N + FR - 1 - j])
            X[kfx:kfx + 3] = s + np.outer(L, X[hx + N] + X[n - 1] - s[0])
        if (tick - wait) % hold == 0:  # the host's tick
            s = X[kfx:kfx + 3].copy(); m = N + tick
            for j in range(m): s = F @ s + np.outer(g, X[hi + m - 1 - j])
            b = s[2]; u = -b - (K[0] * s[0] + K[1] * s[1] + K[2] * (X[i1] + b) + K[3] * (X[ia] + b))
            f = min(omega * H, 1.0)
            x1 = X[i1] + f * (u - X[i1]); a = X[ia] + f * (x1 - X[ia]); X[i1], X[ia] = x1, a
        acc = eng * eng * (X[ia] - X[ie]) - 2 * eng * X[iw]; X[iw] = X[iw] + DT * acc; rates.append(X[iw].copy()); X[ie] = X[ie] + DT * X[iw]
        plate = X[dr + D - 1].copy(); X[dr + 1:dr + D] = X[dr:dr + D - 1].copy(); X[dr] = X[ie]
        lagged = X[il] + (1 - np.exp(-DT / lag)) * (X[ia] - X[il]); X[il] = lagged
        X[hi + 1:hi + M] = X[hi:hi + M - 1].copy(); X[hi] = lagged
        X[iv] = X[iv] + DT * (plate - kappa * X[ix] - damp * X[iv]); X[ix] = X[ix] + DT * X[iv]
        X[hx + 1:hx + N + 1] = X[hx:hx + N].copy(); X[hx] = X[ix]
    if noise is not None:  # mm: the plate's rate rms (deg/s) that the frames' noise makes
        from scipy.linalg import solve_discrete_lyapunov
        A, b = X.copy(), X[:, n - 1].copy(); A[:, n - 1] = 0; A[n - 1] = 0; b[n - 1] = 0
        if np.abs(np.linalg.eigvals(A)).max() >= 1: return float("nan")
        P = solve_discrete_lyapunov(A, np.outer(b, b) * noise**2); R = np.array(rates)
        return float(np.sqrt(np.mean([q[:-1] @ P[:-1, :-1] @ q[:-1] + (q[-1] * noise) ** 2 for q in R]))) / 110.4
    X[n - 1] = 0
    if give_map: return X, ix, iv
    w = np.linalg.eigvals(X); w = w[np.abs(w) > 1e-9]; s = np.log(w) / (FR * DT); s = s[(np.abs(s.imag) > 3) & (np.abs(s.imag) < 250)]; k = s[s.real.argmax()]
    return k.real, abs(k.imag) / 2 / np.pi

HZ = np.arange(0.5, 6.01, 0.125)
def edges(**kw):
    q = np.array([loop((2 * np.pi * h) ** 2, **kw) for h in HZ])
    first = lambda lim: next((HZ[i] - .125 + .125 * (lim - q[i - 1, 0]) / (q[i, 0] - q[i - 1, 0]) if i else HZ[0] for i in range(len(HZ)) if q[i, 0] > lim), None)
    return first(0.0), first(1.5), q[:, 0].max(), HZ[q[:, 0].argmax()], loop(0.0, **kw)[0]

if __name__ == "__main__":
    print(f"{'':44s} noise: stuck  free | unstable from   from (damping 3/s)   worst growth   at    free ball")
    def row(name, **kw):
        a, b, m, h, f = edges(**kw); st, fr = loop((2 * np.pi * 15) ** 2, damp=60.0, noise=0.1, **kw), loop(0.0, noise=0.1, **kw); print(f"{name:44s}       {st:5.1f} {fr:5.1f} | {a if a else 9:6.2f} Hz      {b if b else 9:6.2f} Hz         {m:+5.1f} /s    {h:4.1f} Hz   {f:+5.1f}", flush=True)
    row("as it is (step 1)")
    row("before step 1 (shaper 18.5)", omega=18.5)
    row("camera 25 -> 10 ms", cam=10)
    row("host acts on the frame at once (4 -> 0 ms)", wait=0)
    row("daemon's filter 135 -> 270 rad/s (-7 ms)", eng=270.0)
    row("daemon's filter 135 -> 400 (-10 ms)", eng=400.0)
    row("drives 7 -> 1 ms", drive=1)
    row("shaper 31.5 -> 45 rad/s (-19 ms)", omega=45.0)
    row("shaper 31.5 -> 63 (-32 ms)", omega=63.0)
    row("shaper 31.5 -> 100 (-43 ms)", omega=100.0)
    row("filter quicker: accel 30 -> 300", kf=KFSpec(accel=300.0))
    for x in (100.0, 1000.0): row(f"filter accel {x:.0f}", kf=KFSpec(accel=x))
    row("filter accel 300, shaper 63, daemon 270", kf=KFSpec(accel=300.0), omega=63.0, eng=270.0)
    row("filter accel 300, daemon 270", kf=KFSpec(accel=300.0), eng=270.0)
    row("filter accel 300, daemon 270, camera 10", kf=KFSpec(accel=300.0), eng=270.0, cam=10)
    row("filter accel 300, bias_walk 2000", kf=KFSpec(accel=300.0, bias_walk=2000.0))
    row("filter accel 300, u 50", kf=KFSpec(accel=300.0), spec=ControlSpec(u=50.0))
    row("filter accel 300, bias_walk 125", kf=KFSpec(accel=300.0, bias_walk=125.0))
    row("filter quicker: noise 0.5 -> 0.25 mm", r=0.0625)
    row("shaper 63 + daemon 270", omega=63.0, eng=270.0)
    row("shaper 63 + daemon 270 + camera 10", omega=63.0, eng=270.0, cam=10)
    row("all of it: + drives 1, wait 0", omega=100.0, eng=400.0, cam=1, drive=1, wait=0)
    row("the same + accel 300", omega=100.0, eng=400.0, cam=1, drive=1, wait=0, kf=KFSpec(accel=300.0))
