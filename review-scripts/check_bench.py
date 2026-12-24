"""The bench against the repo's own run: the same case through evals/scenarios.py run (Trial.run) and through rvbench.advance, the ball's truth compared."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import rvbench as B
from evals.scenarios import run

t = time.time()
case = {"kind": "steps", "at": 1.0, "every": 1.2, "to": [(60.0, 0.0), (0.0, 0.0)], "duration": 3.0}
_, own = run(case, "tennis", seed=0)
t1 = time.time()
v = B.Variant(way="shares")
trial, law, p = B.setup("tennis", v, 0)
t0 = p.t
p.place_ball((0, 0))
for i, x in enumerate(case["to"]):
    trial.runner.at(t0 + 1.0 + 1.2 * i, lambda q, x=x: law.set_target(x))
mine = B.advance(trial, 3.0)
t2 = time.time()
x = np.column_stack([np.interp(mine["t"] - t0, own["t"], own["pos"][:, k]) for k in (0, 1)])
d = np.hypot(*(x - mine["pos"]).T)[2:-2]
print(f"{len(d)} samples, largest difference of the ball's place {d.max():.6f} mm; wall {t1 - t:.1f} s (own) {t2 - t1:.1f} s (bench)")
