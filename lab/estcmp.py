import sys
sys.path.insert(0, "lab")
import numpy as np, time
from estlab import *
tapes = load()
print(len(tapes), [ (d["ball"], d["law"], d["test"], round(d["drag"]), round(d["hold"])) for d in tapes][:3])
def mainb(d): return d["main"]
def maing(d):  # the main filter's bias, the true drag taken out
    m = d["main"].copy(); v = m[:, 2:4]; s = np.maximum(np.hypot(*v.T), 10)[:, None]
    m[:, 4:6] += d["drag"] * v / s
    return m
def prior(d):
    m = d["main"].copy(); m[:, 4:6] = 0; return m
score("nothing (0)", prior, tapes)
score("main b", mainb, tapes)
score("main b, drag taken out", maing, tapes)
for a in sys.argv[1:] or [""]:
    o = {q.split("=")[0]: float(q.split("=")[1]) for q in a.split(",") if q}
    score("roll " + a, roll_est(**o), tapes)
