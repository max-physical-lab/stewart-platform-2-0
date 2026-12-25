"""PROBE. What a point of G1, G2 is missed by when the ball lies far from it: the push, its bound, and what holds the ball. Mind the ball's truth is the simulator's.
python probes/stuckpoint.py TEST/SEED[-SEED] …   (of a range: only the points that end 16 mm off or more)"""
import math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
import numpy as np
import fast
from ballsim import relief
from control.balancer import Balancer

held, log = {}, []
step, was, bound = fast.step, Balancer.__call__, Balancer._most
used = [float('nan')]


def most(self, d, age, est):
    used[0] = bound(self, d, age, est)
    return used[0]


def stepped(s, P, waves, *a):
    held.update(s=s, P=P, waves=waves)
    return step(s, P, waves, *a)


def called(self, t, est):
    used[0] = float('nan')
    out = was(self, t, est)
    if est["ok"] and "pull" in est:
        s = held["s"]
        d = math.dist(est["pos"], self.r)
        log.append((t, s[0], s[1], math.hypot(s[2], s[3]), d, est["lies"], est["drag"], *est["level"], *est["pull"], self.push, used[0], *self.a, *relief(s, held["P"], held["waves"], 0.0, 0.0), *self.r))
    return out


fast.step, Balancer.__call__, Balancer._most = stepped, called, most
jobs = []
for job in sys.argv[1:]:
    test, seeds = job.split("/")
    lo, _, hi = seeds.partition("-")
    jobs += [(test, n, 16.0 if hi else 0.0) for n in range(int(lo), int(hi or lo) + 1)]
for test, seed, least in jobs:
    job = f"{test}/{seed}"
    log.clear()
    v, rows, base = fast.fly("main", test, int(seed), "tennis", keep=True)
    lev = fast.draw(int(seed))[0]
    up = 9806.65 / (1 + fast.B.k) * np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    if least and not any(p[0] == "stuck" and p[1] >= least for p in v["points"]):
        continue
    L, prog = np.array(log), fast.balltests.program(test, int(seed))
    hold = 9806.65 / (1 + fast.B.k) * held["P"][2]
    print(f"== {job} {'ok' if v['ok'] else v.get('fail')}; base pulls {up[0]:.0f},{up[1]:.0f}; a ball that lies is held by up to {hold:.0f} mm/s2; points {v['points']}")
    ends = [q[0] for q in prog.targets[1:]] + [prog.secs]
    print("  s in the point | ball off | lies drag | level's error | pull believed, true (dent + base) | push most | the tilt's pull, with the base's and the dent's: net on the ball, of it to the target")
    for n, ((a, x, y), b) in enumerate(zip(prog.targets, ends)):
        if n < len(v["points"]) and v["points"][n][0] in ("stuck", "late") and (not least or v["points"][n][0] == "stuck" and v["points"][n][1] >= least):
            print(f" point {n} {v['points'][n]}")
            w = L[(L[:, 0] >= base + a + 1.5) & (L[:, 0] < base + b)]  # from 1.5 s into the point on
            lay, net = w[w[:, 5] > 0], w[:, 13:15] + up + w[:, 15:17]
            to = (w[:, 17:19] - w[:, 1:3]) / np.maximum(np.hypot(*(w[:, 17:19] - w[:, 1:3]).T), 1e-6)[:, None]
            again = int(np.sum(np.diff(w[:, 5]) > 0))
            print(f"  from 1.5 s on: it comes to lie {again} times ({again / max(w[-1, 0] - w[0, 0], 1e-3):.1f} a second), lies {100 * len(lay) / len(w):.0f} % of the time, moves within {np.ptp(w[:, 1]):.1f} x {np.ptp(w[:, 2]):.1f} mm;"
                  f" push most {w[:, 11].max():.0f}, of the time it lies the pull is at its bound (within 1 %) {100 * np.mean(np.hypot(*(lay[:, 13:15] + lay[:, 7:9]).T) > 0.99 * lay[:, 12]) if len(lay) else 0:.0f} %; the bound {np.nanmin(w[:, 12]) if len(lay) else 0:.0f} to {np.nanmax(w[:, 12]) if len(lay) else 0:.0f};"
                  f" tilt and base pull it to the target by {np.median(((w[:, 13:15] + up) * to).sum(1)):.0f}, at most {((w[:, 13:15] + up) * to).sum(1).max():.0f}; the dent holds against it with {np.median(-(w[:, 15:17] * to).sum(1)):.0f}, at most {(-(w[:, 15:17] * to).sum(1)).max():.0f}, and its friction {hold:.0f} more; drag believed {w[:, 6].min():.0f} to {w[:, 6].max():.0f}")
            for t in np.linspace(base + a + 0.4, base + b - 0.02, 8):
                q = L[min(np.searchsorted(L[:, 0], t), len(L) - 1)]
                dent, tilt, net = q[15:17], q[13:15], q[13:15] + up + q[15:17]
                to = (q[17:19] - q[1:3]) / max(math.hypot(*(q[17:19] - q[1:3])), 1e-6)
                print(f"  {t - base - a:5.2f} | {q[4]:5.1f} | {q[5]:.0f} {q[6]:4.0f} | {math.hypot(*(q[7:9] - up)):4.0f} | {q[9]:5.0f} {q[10]:5.0f}, {dent[0] + up[0]:5.0f} {dent[1] + up[1]:5.0f} | {q[11]:5.0f} {q[12]:5.0f} | {math.hypot(*tilt):5.0f}, net {math.hypot(*net):5.0f}, to the target {net @ to:5.0f}", flush=True)
