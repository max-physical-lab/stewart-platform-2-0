"""How far a ball goes until it lies on a plate left level (or off by a little), from a speed; no law."""
import sys
sys.path.insert(0, "lab"); sys.path.insert(0, ".")
import numpy as np, fast
from ballsim import params, start, step
rng = np.random.default_rng(1)
for v0 in (0, 20, 40, 60, 80, 120):
    for off in (0.0, 0.5, 1.0):
        D, T = [], []
        for i in range(150):
            ball, way = fast.truth_of("tennis", i % 40)
            P, W = params(ball, way)
            s = start(0, 0, 1000 + i)
            a, b = rng.uniform(0, 2 * np.pi, 2)
            s[2:4] = v0 * np.cos(a), v0 * np.sin(a)
            s[16] = 0.0
            o = np.radians(off)
            last = 0.0
            for j in range(150):
                step(s, P, W, o * np.cos(b), o * np.sin(b), 0.0, 0.0, 1 / 2400, 24)
                if np.hypot(s[2], s[3]) > 3: last = (j + 1) / 100
            D.append(np.hypot(s[0], s[1])); T.append(last)
        D = np.array(D)
        print(f"v {v0:4d} off {off:.1f} deg: went p50 {np.median(D):5.1f} p90 {np.percentile(D,90):5.1f} max {D.max():5.1f} mm; still after p50 {np.median(T):.2f} p90 {np.percentile(T,90):.2f} s; >5 {100*np.mean(D>5):3.0f}% >10 {100*np.mean(D>10):3.0f}%")
