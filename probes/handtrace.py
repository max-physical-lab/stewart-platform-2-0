"""PROBE. What the filter believes and how far the plate leans while a hand carries, holds and lets go: python probes/handtrace.py CASE/TRUTH/LEAN/SEED …"""
import math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
from poison import fly

for job in sys.argv[1:]:
    case, truth, lean, seed = job.split("/")
    v, z = fly(case, truth, float(lean), int(seed), keep=True)
    dwell = float(case.partition("dwell=")[2].partition("+")[0] or 3.0)
    print(f"== {job}: hits {v['hits']} past {v['past']:.0f} mm, tilt at letting go {v['tilt0']:.1f} deg")
    print(" s from the grab | ball r, true speed | tilt deg | lies drag gain | pull - level, level (mm/s2) | bias")
    for t in np.arange(5.3, 5.5 + dwell + 0.5, 0.03):
        r = z[min(int(np.searchsorted(z[:, 0], t)), len(z) - 1)]
        print(f"{r[0] - 5:6.2f}{' held' if 5.5 <= r[0] < 5.5 + dwell else ' free' if r[0] >= 5.5 + dwell else ' goes'} | {math.hypot(r[1], r[2]):5.1f} {math.hypot(r[3], r[4]):4.0f} | {math.hypot(r[5], r[6]) * 0.00906:5.1f} | {r[14]:.0f} {r[13]:4.0f} {r[15]:5.2f} | {math.hypot(r[9] - r[7], r[10] - r[8]):4.0f} {math.hypot(r[7], r[8]):4.0f} | {math.hypot(r[11], r[12]):4.0f}")
