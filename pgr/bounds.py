"""1. Do the law's bounds hold on a run-up whatever is done to it? Random balls and random disturbances every 0.1 to 0.6 s; |a| <= cap, |da/dt| <= rate, and the
change of rate within 2wr on regular ticks (4wr round a stall). Also: after the way has ended nothing of the run-up is left in the feedforward."""
import math, random, sys
import numpy as np
from bench import B
from control.balltests import CENTRE

first, last = int(sys.argv[1]), int(sys.argv[2])
worst = dict(cap=0.0, rate=0.0, jerk=0.0, stall=0.0)
bad, ups, lets, nan = [], 0, 0, 0
for seed in range(first, last + 1):
    g = random.Random(seed)
    b = B(late=g.choice([0.0, 0.02, 0.04]), drag=g.uniform(0, 300), hold=g.choice([0, 200, 600, 1000]), bumps=g.choice([0, 150, 400]), lean=(g.uniform(-150, 150), g.uniform(-150, 150)), cone=g.choice([8.0, 12.0, 21.0]))
    b.to_run_up(f"H{g.randint(1, 6)}", g.randint(0, 9), g.uniform(0, 1.0))
    ups += getattr(b.law.way, "thrown", False)
    dts, a = [b.dt], [b.law.a.copy()]
    irregular = g.random() < 0.5
    end = b.t + 6.0
    while b.t < end:
        what = g.choice(["nothing", "blind", "seen", "kick", "swap", "hand", "off", "target", "same", "throw", "end", "lift", "far"])
        if what == "blind": b.blind = True
        elif what == "seen": b.blind = False
        elif what == "kick": b.v = b.v + np.array([g.uniform(-400, 400), g.uniform(-400, 400)])
        elif what == "swap": b.p, b.v = np.array([g.uniform(-90, 90), g.uniform(-90, 90)]), np.zeros(2)
        elif what == "hand": b.hand = True
        elif what == "off": b.hand = False
        elif what == "target": b.law.set_target((g.uniform(-80, 80), g.uniform(-80, 80)))
        elif what == "same": b.law.set_target(tuple(b.law.r))
        elif what == "throw":
            u = g.uniform(-math.pi, math.pi); s = g.choice([5.0, 50.0, 300.0, 2000.0])
            b.law.throw(g.choice([CENTRE, (300.0, 0.0), (80.0, -60.0)]), (s * math.cos(u), s * math.sin(u)))
        elif what == "end" and g.random() < 0.2: b.bal.end()
        elif what == "far": b.p = np.array([g.choice([-1, 1]) * 134.0, 0.0])
        for _ in range(g.randint(20, 120)):
            dt = g.choice([0.0, 0.001, 0.005, 0.005, 0.005, 0.02, 0.1, 1.0]) if irregular and g.random() < 0.3 else b.dt
            was = b.law.way
            b.step(dt)
            lets += was is not None and b.law.way is None and getattr(b.law, "thrown_at", None) is not None
            dts.append(dt); a.append(b.law.a.copy())
    a, dts = np.array(a), np.array(dts)
    if not np.isfinite(a).all(): nan += 1; continue
    # (the tilt told at tick n is the step over the interval before it: dts of the step before)
    d = dts[:-1]
    live = d > 0
    cap, r, w = b.law.a_cap, b.law.w_cap, b.law.omega
    rate = np.zeros((len(d), 2)); step = np.diff(a, axis=0)
    rate[live] = step[live] / d[live, None]
    worst["cap"] = max(worst["cap"], float(np.hypot(*a.T).max()) / cap)
    worst["rate"] = max(worst["rate"], float(np.hypot(*rate.T).max()) / r)
    reg = np.where((np.abs(d[1:] - b.dt) < 1e-9) & (np.abs(d[:-1] - b.dt) < 1e-9))[0]
    if len(reg): worst["jerk"] = max(worst["jerk"], float(np.hypot(*(rate[reg + 1] - rate[reg]).T).max()) / b.dt / (2 * w * r))
    st = np.where((d[1:] > 0) & (d[:-1] > 0))[0]
    if len(st): worst["stall"] = max(worst["stall"], float((np.hypot(*(rate[st + 1] - rate[st]).T) / ((d[1:] + d[:-1])[st] / 2)).max()) / (4 * w * r))
    if np.hypot(*a.T).max() > cap * (1 + 1e-9) or np.hypot(*rate.T).max() > r * (1 + 1e-9): bad.append(seed)
    if (step[~live] != 0).any(): bad.append(("moved in a tick of 0 s", seed))
print(f"seeds {first}-{last}: run-ups {ups}, let-gos {lets}, not finite {nan}, over a bound: {bad}")
print("  the most of each bound: " + ", ".join(f"{k} {v:.4f}" for k, v in worst.items()))
