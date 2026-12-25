"""Two frames dt apart that both have a rolling ball 6 mm off: what the filter says next."""
import numpy as np, math
from control.estimator import BallKF
for dt in (8e-3, 1e-3, 1e-4, 1e-6):
    k, r = BallKF(0.55), np.random.default_rng(0); t = 0.0
    for i in range(400):
        k.predict(t, np.zeros(2))
        if i % 2 == 0: k.correct(t, np.array([40 * t, 0]) + r.normal(0, .15, 2))
        t += 1 / 250
    z = np.array([40 * t + 6, 0]); k.predict(t, np.zeros(2)); k.correct(t, z); k.predict(t + dt, np.zeros(2)); k.correct(t + dt, z + [0.0, 0.3])
    s = k.state(); print(f"{1e3*dt:g} ms apart: speed {np.hypot(*s['vel']):.0f} mm/s (true 40)", end="; ")
    k.predict(t + dt + 0.005, np.zeros(2)); print("5 ms later at", k.state()["pos"].round(0))
