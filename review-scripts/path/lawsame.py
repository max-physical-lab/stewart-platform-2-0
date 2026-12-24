"""The old and the new law on the same orders: a point ball on an ideal plate, targets, throws (mode H), pushes,
losses and resets at random times; every pose compared bit for bit. (No throw where `plan` is 0: there a target told in the middle of one ends it now.)"""

import sys, os, numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import oldbal
from control import balancer as new

k = 0.55
ticks = diff = ways = throws = 0
for seed in range(60):
    logs = []
    for M in (oldbal, new):
        rng = np.random.default_rng(seed)
        spec = M.ControlSpec(plan=0.0 if seed % 10 == 9 else 0.5)
        law = M.Balancer(k, (0, 0, 60.0), 21.2, spec, lag=0.005)
        law.shape(18.5, 4700.0)
        p, v = rng.uniform(-80, 80, 2), rng.uniform(-100, 100, 2)
        b = rng.uniform(-30, 30, 2)
        t = 0.0
        out = []
        lost = 0
        late = [np.zeros(2)] * 32
        for i in range(12000):
            t += 0.00125 * (1 if rng.random() > 0.002 else rng.integers(2, 40))
            u = rng.random()
            if u < 0.0012:
                law.set_target(rng.uniform(-70, 70, 2))
            elif u < 0.0016:
                law.set_target(law.r.copy())
            elif u < 0.0019:
                v = v + rng.uniform(-250, 250, 2)
            elif u < 0.0021:
                lost = int(rng.integers(1, 500))
            elif u < 0.00215:
                law.reset(t)
            elif u < 0.0030 and seed % 10 != 9:
                law.throw(rng.uniform(-30, 30, 2), rng.uniform(-250, 250, 2))
                throws += 1
            lost = max(lost - 1, 0)
            pose = law(t, {"ok": not lost, "pos": p + rng.normal(0, 0.3, 2), "vel": v + rng.normal(0, 3, 2), "bias": b})
            out.append(np.r_[pose, law.a, law.x1, law.goal(t), 0 if law.way is None else law.way.duration])
            late.append(law.a.copy())
            v = v + (late.pop(0) + b) * 0.00125
            p = p + v * 0.00125
            if np.hypot(*p) > 130:
                p *= 130 / np.hypot(*p)
                v *= 0
        logs.append(np.array(out))
    ticks += len(logs[0])
    diff += int((logs[0] != logs[1]).any(1).sum())
    ways += int((np.diff(logs[0][:, -1]) != 0).sum())
print("ticks", ticks, "throws", throws // 2, "way changes", ways, "ticks that differ", diff)
sys.exit(diff > 0)
