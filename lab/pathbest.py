"""Of each path level: the share of each bound the path itself asks (1: all), and the least error left when it is made as small as the bounds ask.
Cases: now (crank 74.3 deg/s), late (400 mm/s² of the tilt and 20 % of its speed kept back for the ball and the feedback), hw (crank 150 deg/s)."""
import math, pickle, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from control import balltests
L = pickle.load(open(Path(__file__).parent / "machine.pkl", "rb"))["limits"]
CAP, DW = float(L.rho[-1]), 2 * L.omega * float(L.rate[0])
dt = 0.004


def uses(p, scale=1.0, keep=0.0, part=1.0, fast=1.0):
    t = np.arange(p.ramp, p.duration - p.ramp, dt) if p.duration > 2 * p.ramp + 1 else np.arange(0, p.duration, dt)
    a = scale * p.at(t, kicked=False)[2]
    j = np.diff(a, axis=0) / dt; dj = np.diff(j, axis=0) / dt
    n = np.minimum(np.hypot(*a.T)[1:] + keep, CAP)
    r = np.interp(n, L.rho, L.rate) * fast * part
    return float((np.hypot(*a.T).max() + keep) / CAP), float((np.hypot(*j.T) / r).max()), float(np.hypot(*dj.T).max() / DW)


def best(p, **kw):
    """(scale, rms mm) of the largest that fits"""
    lo, hi = 0.0, 1.0
    if max(uses(p, 1.0, **kw)[:2]) <= 1:
        return 1.0, 0.0
    for _ in range(18):
        s = (lo + hi) / 2
        lo, hi = (s, hi) if max(uses(p, s, **kw)[:2]) <= 1 else (lo, s)
    t = np.arange(0, p.duration, dt)
    r = p.at(t, kicked=False)[0]; mid = np.zeros(2)
    return lo, float((1 - lo) * math.sqrt((np.hypot(*(r - r.mean(0)).T) ** 2).mean()))


print("level  speed | lean  tilt speed  its change | best rms now  late  hw")
for i in range(1, len(balltests.LEVELS["F"]) + 1):
    rows = []
    for s in range(6):
        p = balltests.program(f"F{i}", s).path
        t = np.arange(0, p.duration, dt)
        v = float(np.hypot(*p.at(t, kicked=False)[1].T).max())
        rows.append((v, *uses(p), best(p)[1], best(p, keep=400.0, part=0.8)[1], best(p, fast=150 / 74.27)[1]))
    m = np.median(rows, axis=0)
    print(f"F{i:<3} {m[0]:6.0f}  | {m[1]:.2f}  {m[2]:.2f}  {m[3]:.2f} | {m[4]:5.1f} {m[5]:5.1f} {m[6]:5.1f}")
