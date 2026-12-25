"""How good the filter's `level` is, and what a ball does once the plate goes to it: python lab/putdown.py TESTS SEEDS TRUTHS [-j 4]. Deg of the level's error after 3, 8 s and at the
end of the run; mm the ball rolls in the 10 s after the plate has been let go to the level, from where it lay, and how many leave the plate."""
import math, sys
from multiprocessing import get_context
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import numpy as np
import fast
from ballsim import G, params, start, step
from control.estimator import BallKF

DEG = G / (1 + fast.B.k) * math.pi / 180


def one(a):
    test, seed, truth = a
    log, orig = [], BallKF.state

    def state(self):
        s = orig(self)
        if s["ok"]:
            log.append((self.t, *s["level"], s["lies"], *s["pull"]))
        return s
    BallKF.state = state
    held, orig_start = [], fast.start

    def start_(*a):
        held.append(orig_start(*a))
        return held[-1]
    fast.start = start_
    v, rows, base = fast.fly("main", test, seed, truth, keep=True)
    BallKF.state = orig
    fast.start = orig_start
    L = np.array(log, float)
    lev = np.asarray(fast.draw(seed)[0], float)
    n_lev = np.array([math.sin(math.radians(lev[1])), -math.sin(math.radians(lev[0]))])
    err = [float(np.hypot(*(L[min(np.searchsorted(L[:, 0], t), len(L) - 1), 1:3] - n_lev * G / (1 + fast.B.k))) / DEG) for t in (3, 8, 1e9)]
    out = []
    ball, way = fast.truth_of(truth, seed)
    P, waves = params(ball, way)
    to_n = (1 + fast.B.k) / G
    # the ball as it lies, the plate to the level and to its pull; then another ball (this one turned) put on each of these plates
    for goal, fresh in ((-L[-1, 1:3], 0), (-L[-1, 4:6], 0), (-L[-1, 1:3], 1), (-L[-1, 4:6], 1)):
        s = start(0.0, 0.0, seed + 1000) if fresh else held[0].copy()
        a, x0, far, off = goal.copy() if fresh else rows[-1, 5:7].copy(), s[:2].copy(), 0.0, False
        for i in range(8000):
            d = goal - a
            n = math.hypot(*d)
            a = a + d * min(1.0, 10 * DEG / 800 / max(n, 1e-9))
            m = a * to_n + n_lev
            step(s, P, waves, m[0], m[1], 0.0, 0.0, 1 / 800 / 3, 3)
            far = max(far, math.hypot(s[0] - x0[0], s[1] - x0[1]))
            if math.hypot(s[0], s[1]) > 125:
                off = True
                break
        out += [far, off]
    return truth, test, seed, *err, bool(L[-1, 3]), math.hypot(*L[-1, 4:6]) / DEG, *out


if __name__ == "__main__":
    tests, seeds, truths = sys.argv[1:4]
    lo, hi = map(int, seeds.split("-"))
    jobs = [(t, s, tr) for tr in truths.split(",") for t in tests.split(",") for s in range(lo, hi + 1)]
    with get_context("spawn").Pool(4) as ex:
        R = ex.map(one, jobs, chunksize=2)
    q = lambda x: "/".join(f"{v:.2f}" for v in np.percentile(x, (50, 90, 100)))
    for tr, t in dict.fromkeys(r[:2] for r in R):
        X = np.array([r[3:] for r in R if r[:2] == (tr, t)], float)
        print(f"{tr:7} {t} n {len(X)} level err deg p50/p90/max 3 s {q(X[:, 0])}  8 s {q(X[:, 1])}  end {q(X[:, 2])} | lies {X[:, 3].mean():.2f} pull deg {q(X[:, 4])} | to level: rolls mm {q(X[:, 5])} off {int(X[:, 6].sum())} | to the pull: {q(X[:, 7])} off {int(X[:, 8].sum())} | another ball on the level: {q(X[:, 9])} off {int(X[:, 10].sum())}, on the pull {q(X[:, 11])} off {int(X[:, 12].sum())}")
