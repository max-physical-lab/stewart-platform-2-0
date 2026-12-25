"""The sets of runs: python jobs.py NAME [args] > jobs.json"""
import json
import math
import sys

import numpy as np

FELT = [(80.0, 1.0), (30.0, 3.0)]
CASES = (dict(case="hold", T=24.0), dict(case="sway"), dict(case="steps"), dict(case="push", dv=150.0), dict(case="push", dv=300.0), dict(case="lean", lean=1.8), dict(case="path", rad=60.0, per=4.0))
FILTERS = ((30, 500), (30, 150), (30, 50), (60, 150), (60, 50), (120, 500), (120, 150), (120, 50), (120, 30), (200, 50))


def kf(f):
    a, w = (float(x) for x in f.split("/"))
    return dict(f=f, kf=dict(accel=a, bias_walk=w))


def felt(filters="30/500", engs="rtbridge,rtold", seeds="8", mute=""):
    """The host as it is on the uneven felt ball."""
    return [dict(c, eng=e, seed=s, px=0.45, ball=dict(els=FELT, uneven=0.9), mute=mute, **kf(f)) for e in engs.split(",") for f in filters.split(",") for s in range(int(seeds)) for c in CASES]


def ball(kind, i):
    """Ball i of the range: `soft`, held elastically by its felt (none to twice the fitted hold, its loss, its unevenness); `hard`, one that sticks and rolls with
    friction (hw/ballsample.py). Radius and inertia over hw/ballsample.py's range for both."""
    u = np.random.default_rng([i, 71]).uniform(size=8)
    of = lambda lo, hi, x: round(float(lo + (hi - lo) * x), 4)
    b = dict(k=of(0.4, 1.13, u[0]), r=round(20.0 * (34.3 / 20.0) ** float(u[1]), 2), uneven=of(0.0, 1.3, u[2]))
    if kind == "soft":
        hold = 0.0 if i == 0 else 2.0 * float(u[3])
        return b | dict(els=[(80.0 * hold, 1.0), (30.0 * hold, 3.0)], c=of(0.2, 2.0, u[4]))
    stick = of(1.5, 6.0, u[3])
    return b | dict(els=[], stick=stick, c=of(0.0, 0.3, u[4]), R=round(9810.0 / (1 + b["k"]) * math.tan(math.radians(stick * of(0.1, 0.6, u[5]))), 1))


def sampled(kind, filters, n="24", first="0"):
    """Balls of the range the host knows nothing of (it goes on taking each for its tennis ball)."""
    return [dict(c, eng="rtbridge", seed=i, px=0.45, ball=ball(kind, i), kind=kind, **kf(f)) for f in filters.split(",") for i in range(int(first), int(first) + int(n)) for c in CASES]


def table(host, filters="30/500", engs="rtbridge", n="20"):
    """The deciding table: the fitted tennis ball and the balls of the range, n seeds each, on the host `host` (the checkout it is run on)."""
    of = {"tennis": lambda i: dict(els=FELT, uneven=0.9), "soft": lambda i: ball("soft", i), "hard": lambda i: ball("hard", i)}
    return [dict(c, host=host, kind=k, eng=e, seed=i, px=0.45, ball=b(i), **kf(f)) for e in engs.split(",") for f in filters.split(",") for k, b in of.items() for i in range(int(n)) for c in CASES[:6]]


print(json.dumps(globals()[sys.argv[1]](*sys.argv[2:])))
