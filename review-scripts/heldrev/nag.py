import cases as c
from loop import *
from more import nags
f = nags(2, 0.1); v = [(b, round(f(b, i)[1])) for i, b in enumerate(c.BALL)]; print("more than 30 mm off:", sum(x > 30 for _, x in v), "of", len(v), v)
