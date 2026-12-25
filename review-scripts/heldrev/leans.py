"""The host's Balance on a plate that leans: what the tests that changed or went used to ask."""
import json, math, sys, numpy as np
from pathlib import Path
from tests import test_ballplay as T
import tests.conftest as C, inspect
rig = None
for n in ("rig_json",):
    f = getattr(C, n); f = getattr(f, "__wrapped__", None) or getattr(f, "__pytest_wrapped__").obj; rig = f() if not inspect.signature(f).parameters else None
new = hasattr(T, "BallKF")
G = 6327.0
def held(deg, way, drag, secs=12.0, start=(0.0, 0.0), **k):
    a = G * math.sin(math.radians(deg)); w = math.radians(way)
    b = T.Bench(rig, xy=start, lean=(a * math.cos(w), a * math.sin(w)), drag=drag, **k)
    out = 0.0
    n = round(secs / T.DT)
    for i in range(n):
        b.step(); out = max(out, float(np.hypot(*b.p)))
        if out > 140: return out, 999.0, 0.0, 999.0
    tail = [math.hypot(x, y) for t, x, y, _ in b.track if t > secs - 2]
    return out, max(tail), float(np.hypot(*b.bal.lean)) / G * 57.3, float(np.hypot(*b.law.a)) / G * 57.3
print("new" if new else "main", "lean deg, drag: farthest / farthest of the last 2 s / level said deg / plate deg")
for drag in (0.0, 5.0, 113.0, 300.0):
    for deg in (1.0, 2.1, 3.0, 4.0, 5.5, 7.0):
        r = [held(deg, w, drag, start=s) for w in (0, 37, 160) for s in ((0.0, 0.0), (60.0, 0.0))]
        print(f"  drag {drag:5.0f} lean {deg:3.1f}: " + "  ".join(f"{x:6.1f}" for x in np.max(np.array(r), axis=0)), flush=True)
