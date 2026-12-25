"""lab/tickcost.py: set_path time and the law tick (median/p95/max, us) following a path, ball on the way led, 31.25 Hz ticks."""
import pickle
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from control import balltests
from control.balancer import Balancer, ControlSpec
from hw.ball import BALLS
from tests.estimates import ball_at

M = pickle.load(open(Path(__file__).parent / "machine.pkl", "rb"))
B = BALLS["tennis"]

for name in ("F6", "F9", "F11", "F17"):
    p = balltests.program(name, 0).path
    law = Balancer(B.k, M["c"], M["cone"], ControlSpec(), lag=M["lag"])
    law.shape(M["limits"].omega, M["limits"].w_cap)
    law.limits = M["limits"]
    law.warm()
    t0 = time.perf_counter()
    law.set_path(p, 0.0)
    set_ms = (time.perf_counter() - t0) * 1e3
    way = law.way
    est = ball_at(p.at(0.0)[0], p.at(0.0)[1])
    ts = []
    t = 0.0
    for i in range(600):
        r, v, a = way.at(t)
        est["pos"] = r
        est["vel"] = v
        t0 = time.perf_counter()
        law(t, est)
        ts.append(time.perf_counter() - t0)
        t += 0.032
    ts = np.array(ts[20:])
    print(
        f"{name} way={'asked' if way is p else 'averaged'} set_path={set_ms:.0f}ms "
        f"tick median={np.median(ts)*1e6:.0f}us p95={np.percentile(ts, 95)*1e6:.0f}us max={ts.max()*1e6:.0f}us",
        flush=True,
    )
