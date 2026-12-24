"""Unknown balls on every level of F, learning against not learning: R 0-440, plate gain by k 0.4-1.13, plate later or earlier than the filter reckons, lean, noise."""
import json
from world import *

SEEDS = range(6)


def draw(n, s):
    g = np.random.default_rng([n, s, 7])
    k = g.uniform(0.4, 1.13)
    a = g.uniform(0, 2 * np.pi)
    return dict(R=float(g.uniform(0, 440)), gain=(1 + K) / (1 + k), err=float(g.uniform(-0.012, 0.015)), noise=float(g.uniform(0.1, 0.6)), lean=tuple(g.uniform(0, 200) * np.array([np.cos(a), np.sin(a)])), seed=s,
                turn=float(np.radians(g.uniform(-1.5, 1.5))))


def one(job):
    n, s = job
    d, w, row = draw(n, s), ladder(n, s), {}
    for name, spec in (("off", OFF), ("on", KFSpec())):
        r = sim(w.duration, w, BallKF(K, spec), **d)
        on = (r["t"] > 3) & (r["t"] < 21)
        row[name] = [rms(r["off"][on]), float(r["off"].max()), float(r["far"].max()), int((r["hit"] > 20).sum()), float(r["tilt"].max()), rms(np.diff(r["a"][on], axis=0) / DT), float(np.median(r["roll"][on])), float(r["roll"].max())]
    return n, s, d, row


if __name__ == "__main__":
    lev = [int(x) for x in sys.argv[1].split(",")]
    G = {}
    for n, s, d, row in pool(one, [(n, s) for n in lev for s in SEEDS]):
        G.setdefault(n, []).append((d, row))
        a, b = row["off"], row["on"]
        say(f"F{n:<2d} s{s} R {d['R']:3.0f} gain {d['gain']:.2f} err {1e3 * d['err']:5.1f} ms | rms {a[0]:5.1f} -> {b[0]:5.1f} max {a[1]:5.1f} -> {b[1]:5.1f} far {a[2]:5.1f} -> {b[2]:5.1f} hits {a[3]} -> {b[3]} tilt {a[4]:4.0f} -> {b[4]:4.0f} rate {a[5]:4.0f} -> {b[5]:4.0f} learnt {b[6]:3.0f} (most {b[7]:3.0f})"
            + ("  WORSE" if b[0] > 1.1 * a[0] + 0.5 or b[1] > a[1] + 5 or b[3] > a[3] else ""))
