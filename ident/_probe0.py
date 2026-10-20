"""probe: does the Balance KF's bias state recover the hidden level?"""
import sys, numpy as np
from balance.scenarios import run
from balance.estimator import G_MM
lv = [float(sys.argv[1]), float(sys.argv[2])]
for ball in ("golf", "pingpong"):
    m, log = run({"kind": "level", "level": lv}, ball, seed=1, duration=float(sys.argv[3]))
    t = log["t"]
    for a, b in ((1, 2), (3, 4), (5, 6), (7, 8)):
        w = (t >= a) & (t < b)
        if not w.any(): continue
        print(ball, f"t[{a},{b})", "bias", np.round(log["bias"][w].mean(0), 1), "cmd rp", np.round(log["cmd"][w][:, 3:5].mean(0), 3),
              "true pose rp", np.round(log["pose"][w][:, 3:5].mean(0), 3), "pos", np.round(log["pos"][w].mean(0), 2), "G", G_MM)
