"""PROBE. What a tick of the balance costs, part by part (µs), in runs of the quick simulator. python probes/cost.py TEST/SEED …"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
import numpy as np
import fast
from control.balancer import Balancer
from control.estimator import BallKF
T = {}


def timed(cls, name):
    f = getattr(cls, name, None)
    if f is None:
        return
    said = T.setdefault(f"{cls.__name__}.{name}", [])

    def g(*a, **k):
        t = time.perf_counter()
        try:
            return f(*a, **k)
        finally:
            said.append(1e6 * (time.perf_counter() - t))
    setattr(cls, name, g)


for c, names in ((Balancer, ("__call__", "_way", "_led", "_most", "_stays")), (BallKF, ("predict", "correct", "state", "restart"))):
    for n in names:
        timed(c, n)
for job in ["G1/1", *sys.argv[1:]]:  # (the first: compiles)
    test, seed = job.split("/")
    for v in T.values():
        v.clear()
    fast.fly("main", test, int(seed), "tennis")
    if job != "G1/1":
        ticks = len(T["Balancer.__call__"])
        print(f"== {job}, {ticks} ticks: us a tick on average {sum(sum(T[k]) for k in ('Balancer.__call__', 'BallKF.predict', 'BallKF.correct', 'BallKF.state')) / ticks:.0f}")
        for k, v in T.items():
            if v:
                print(f"  {k:20} calls {len(v):6}  mean {np.mean(v):6.1f}  p99 {np.percentile(v, 99):6.1f}  most {max(v):7.1f}  of a tick {sum(v) / ticks:6.1f}")
