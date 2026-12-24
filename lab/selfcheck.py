"""the correction's speed and acceleration are its derivatives, for the memory and for the two numbers"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, laps
r = np.random.default_rng(1); c = laps.Corr(1.8, 3, 40.0, (20.0, 1.5)); c.old = r.normal(size=7) + 1j * r.normal(size=7); c.new = r.normal(size=7) + 1j * r.normal(size=7); c.sw, c.over = 10.0, 1.0
p, T = laps.made("F10", 1.0, 3); two = laps.Two(p, T); two.new = np.array([0.03, 0.1])
for name, f, end in (("memory", c.at, 40.0), ("two numbers", two.at, p.duration)):
    t = np.arange(0.1, end - 0.1, 1e-3); P, V, A = np.array([f(x) for x in t]).T
    print(name, "| speed off by", round(np.abs(np.gradient(P, 1e-3) - V)[2:-2].max(), 3), "of", round(np.abs(V).max(), 1), "| acceleration off by", round(np.abs(np.gradient(V, 1e-3) - A)[2:-2].max(), 2), "of", round(np.abs(A).max(), 1), "| ends", round(abs(P[0]), 4), round(abs(P[-1]), 4))
