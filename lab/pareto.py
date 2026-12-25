"""LAB. The law's and the filter's numbers against a ball on a spring, the camera's noise and a free ball that is pushed. python lab/pareto.py N SEED -o FILE [-j 4]
Four numbers matter (the others only scale them): ControlSpec u and v at e = 4, KFSpec accel and bias_walk at meas_mm = 0.5."""
import argparse, json, math, sys
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from control.balancer import ControlSpec
from control.estimator import KFSpec
from lab.delay import loop

HZ = (0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0)

def one(q):
    kw = {"spec": ControlSpec(u=q["u"], v=q["v"]), "kf": KFSpec(accel=q["accel"], bias_walk=q["walk"]), "omega": q.get("omega", 31.5), "eng": q.get("eng", 135.0), "cam": q.get("cam", 25)}
    try:
        g = [loop((2 * math.pi * h) ** 2, **kw)[0] for h in HZ]
        X, ix, iv = loop(0.0, give_map=True, **kw)
        if np.abs(np.linalg.eigvals(X)).max() >= 1: return None
        s = np.zeros(len(X)); s[iv] = 1.0; x = []
        for _ in range(400): x.append(s[ix]); s = X @ s
        x = np.array(x); c = np.cumsum(x) * 0.008
        late = lambda y: float(np.flatnonzero(np.abs(y) > 0.05 * np.abs(y).max())[-1] * 0.008)
        return q | {"stuck": loop((2 * math.pi * 15) ** 2, damp=60.0, noise=0.1, **kw), "free": loop(0.0, noise=0.1, **kw), "growth": g, "push": float(np.abs(x).max()), "push_s": late(x), "load": float(np.abs(c).max()), "load_s": late(c)}
    except (ValueError, np.linalg.LinAlgError):
        return None

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("n", type=int); ap.add_argument("seed", type=int); ap.add_argument("-o", required=True); ap.add_argument("-j", type=int, default=4)
    a = ap.parse_args(); r = np.random.default_rng(a.seed); lg = lambda lo, hi: float(math.exp(r.uniform(math.log(lo), math.log(hi))))
    first = [dict(u=100., v=100., accel=30., walk=500.), dict(u=100., v=100., accel=30., walk=500., omega=18.5), dict(u=50., v=100., accel=300., walk=500.), dict(u=100., v=100., accel=300., walk=500.)] if a.seed == 0 else []
    jobs = first + [dict(u=lg(8, 250), v=lg(20, 2000), accel=lg(30, 3000), walk=lg(50, 3000)) for _ in range(a.n)]
    with Pool(a.j) as p, open(a.o, "w") as out:
        for v in p.imap(one, jobs, chunksize=4):
            if v: out.write(json.dumps(v) + "\n"); out.flush()

if __name__ == "__main__":
    main()
