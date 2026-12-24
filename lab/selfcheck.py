"""the correction's speed and acceleration are its derivatives; the learner finds a made-up error that repeats"""
import sys, math, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, laps
r = np.random.default_rng(1); c = laps.Corr(1.8, 3, 40.0, (20.0, 1.5)); c.old = r.normal(size=7) + 1j * r.normal(size=7); c.new = r.normal(size=7) + 1j * r.normal(size=7); c.sw, c.over = 10.0, 1.0
t = np.arange(0, 40, 1e-3); P, V, A = np.array([c.at(x) for x in t]).T
print("speed off by", np.abs(np.gradient(P, 1e-3) - V)[2:-2].max(), "of", np.abs(V).max(), "| acceleration off by", np.abs(np.gradient(V, 1e-3) - A)[2:-2].max(), "of", np.abs(A).max(), "| standing", np.abs(P[(t > 20.5) & (t < 21.0)]).max(), "| ends", abs(P[0]), abs(P[-1]))
