"""The filter under anything: NaN, negative variance, runaway numbers. Frames through the gate or not."""
import sys; from loop import *
from control.estimator import BallKF
from control.balancer import _clip
bad = {}; big = dict(vel=0.0, pull=0.0, level=0.0, pos=0.0, neg=0.0, asym=0.0)
t0 = __import__("time").time()
for seed in range(60):
    rng = np.random.default_rng(seed); kf, t, p, v = BallKF(0.55), 0.0, np.zeros(2), np.zeros(2); mode = seed % 6
    for i in range(4000):
        dt = float(rng.choice([1e-6, 1e-4, 1/800, 1/200, 0.05, 0.3, 1.0], p=[.02,.03,.2,.7,.03,.015,.005])); t += dt
        a = rng.normal(0, [0, 300, 2500][seed % 3], 2); a = a * min(1, 2500 / max(np.hypot(*a), 1e-9)); kf.predict(t, a)
        v = np.clip(v + a * dt, -2000, 2000); p = np.clip(p + v * dt, -120, 120)
        if rng.random() < 0.5:
            te = t - float(rng.choice([0, 1e-7, 0.004, 0.025, 0.14, 0.2]))
            z = p + rng.normal(0, [0.2, 0.2, 2.0, 0.0, 10.0, 60.0][mode], 2)
            kf.correct(te, z, float(rng.choice([0, 0, 0, 4.0, 1e4])))
        if rng.random() < 0.001: kf.restart()
        s = kf.state()
        if not all(np.isfinite(np.asarray(x, float)).all() for k, x in s.items() if k != "seen"): bad.setdefault(seed, (i, "nan")); break
        big["level"] = max(big["level"], float(np.hypot(*s["level"])))
        if s["ok"]:
            for k in ("vel", "pull", "pos"): big[k] = max(big[k], float(np.hypot(*s[k])))
            P = kf.P; d = np.diag(P); big["neg"] = min(big["neg"], float(d.min())); sz = np.sqrt(np.maximum(d, 1e-12)); big["asym"] = max(big["asym"], float(np.abs((P - P.T) / np.outer(sz, sz)).max()))
print("NaN in", bad, {k: float(f"{v:.3g}") for k, v in big.items()}, "%.0f s" % (__import__("time").time() - t0))
