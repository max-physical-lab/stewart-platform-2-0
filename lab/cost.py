"""ms a plan takes: today's `onward` and `plan`, and the prototype's (the same, solved again for the rate at the tilt reached). One core."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import protos
from fast import B, M
from control.pointplan import onward, plan
law, _ = protos.make("fast:", B.k, M)
law.shape(M["limits"].omega, M["limits"].w_cap); law.limits = M["limits"]
rng = np.random.default_rng(0)
est = dict(ok=True, bias=np.array([100.0, 50.0]))
T = {n: [] for n in ("onward today", "onward proto", "plan today", "plan proto")}
for _ in range(400):
    p, to = rng.uniform(-70, 70, (2, 2)); v = rng.uniform(-200, 200, 2); a = rng.uniform(-500, 500, 2)
    for n, f in (("onward today", lambda: onward((p, v, a), to, 1142, 2166, 600)), ("onward proto", lambda: law._quick(lambda x, j: onward((p, v, a), to, x, j, 600), est)),
                 ("plan today", lambda: plan(p, v, to, 1142, 2166, 600)), ("plan proto", lambda: law._quick(lambda x, j: plan(p, v, to, x, j, 600), est))):
        t = time.perf_counter(); f(); T[n].append(1e3 * (time.perf_counter() - t))
for n, x in T.items():
    print(f"{n:14} ms p50 {np.median(x):.2f} p99 {np.percentile(x, 99):.2f} max {max(x):.2f}")
