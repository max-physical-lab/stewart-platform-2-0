"""REAL recordings (jobdesk exec only): the resistance the product's filter learns from them, and how well it foretells where the rolling ball is H s later, the
tilt sent meanwhile known; without it, learnt, and told 113 mm/s². python real.py …/recordings/derived/TAPE.npz…"""
import sys, os, math, statistics as st, numpy as np
from hw.ball import BALLS
from control.estimator import ball_accel, BallKF, KFSpec, resistance
K = BALLS["tennis"].k; LAT = 0.025; H = 0.2
V = {"none": lambda: BallKF(K, KFSpec(roll_max=0.0, answer_max=0.0)), "roll": lambda: BallKF(K, KFSpec(answer_max=0.0)), "both": lambda: BallKF(K)}
def ahead(kf, i, T, A, h):
    x, v = (kf.x[:, n].copy() for n in range(2)); b, roll, answer = kf.state()["led"]; j = i
    while T[j] < T[i] + h and j + 1 < len(T):
        dt = T[j + 1] - T[j]; a = A[j] * answer + b + resistance(v, roll); x = x + v * dt + a * dt * dt / 2; v = v + a * dt; j += 1
    return x, T[j]
def look(name):
    d = np.load(name, allow_pickle=False); name = os.path.basename(name)[:-4]; lev = np.zeros(6); lev[3:5] = d["level"]
    T = d["tick_t"].astype(float); A = np.array([ball_accel(np.asarray(p, float) - lev, K) for p in d["setpoint"]]); ok = np.isfinite(d["ball_xy"][:, 0])
    ft, fx, rd = (d[c][ok].astype(float) for c in ("ball_t", "ball_xy", "ready")); rd = np.where(np.isfinite(rd), np.maximum(rd, ft), ft + LAT); kick = np.asarray(d["kicks"], float)
    i0 = int(np.searchsorted(T, ft[0] + LAT)); i1 = int(np.searchsorted(T, ft[-1])); out = {}
    for k, make in V.items():
        kf = make(); kf.t = T[max(i0 - 100, 0)]; f = 0; e = []; hist = []
        while ft[f] < kf.t: f += 1
        for i in range(max(i0 - 100, 0) + 1, i1):
            kf.predict(T[i], A[i - 1], True)
            while f < len(ft) and rd[f] <= T[i]:
                kf.correct(ft[f], fx[f]); f += 1
                if f % 6 == 0 and kf.x is not None and T[i] > T[i0] + 3 and T[i] + H < T[i1 - 1]:
                    p, at = ahead(kf, i, T, A, H); z = np.array([np.interp(at, ft, fx[:, 0]), np.interp(at, ft, fx[:, 1])]); s = math.hypot(*kf.x[:, 1])
                    if s > 60 and not (np.abs(kick - at) < 0.6).any() and math.hypot(*z) < 105 and math.hypot(*kf.x[:, 0]) < 105 and ft[min(np.searchsorted(ft, at), len(ft) - 1)] - at < .04: e.append(math.dist(p, z))
            if i % 2400 == 0: f_ = kf.fit.now; hist.append(f"{f_.roll:.0f}±{f_.roll_sd:.0f}/{f_.answer:.2f}±{f_.answer_sd:.2f}/{math.hypot(*f_.level):.0f}")
        out[k] = (float(np.sqrt(np.mean(np.square(e)))) if e else float("nan"), len(e), hist)
    print(name, f"{T[i1-1]-T[i0]:.0f} s", " | ".join(f"{k} {r[0]:.2f}" for k, r in out.items()), "n", out["none"][1], "learnt", out["both"][2], flush=True)
    return out
if __name__ == "__main__":
    G = []
    for n in sys.argv[1:]:
        try: G.append(look(n))
        except Exception as e: print(n, type(e).__name__, str(e)[:200], flush=True)
    for k in V: print(f"{k:10s} error {H:g} s ahead, median of the runs {st.median(g[k][0] for g in G if g[k][1]):.2f} mm")
