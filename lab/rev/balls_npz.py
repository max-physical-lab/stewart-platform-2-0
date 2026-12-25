import sys, numpy as np, pickle
sys.path.insert(0, "lab")
from ballsim import params
from dataclasses import replace
from hw.ball import BALLS
from hw.ballsample import sample_ball
out = {}
for n in ("golf", "tennis", "pingpong"): out[n] = (BALLS[n], *params(BALLS[n]))
for s in range(8): 
    b = replace(BALLS["tennis"], relief_seed=float(s)); out[f"tennis{s}"] = (b, *params(b))
for s in range(60): b = sample_ball(s); out[f"rand{s}"] = (b, *params(b))
pickle.dump({n: (b.k, b.radius*1e3, P, w) for n, (b, P, w) in out.items()}, open(sys.argv[1], "wb"))
