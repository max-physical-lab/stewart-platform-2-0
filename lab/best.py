"""What the machine could do at best on the discrete targets: the ball's whole motion planned anew at every order, for the least time until it is within 10 mm
of the target and stays, within the plate's tilt (a disk), its speed (falling toward the cone's edge) and its acceleration, solved as a cone program.
    uv run --with cvxpy --with clarabel python lab/best.py CASE LEVELS SEEDS > lab/out/best-CASE.jsonl

CASE  now   the law's limits of today (crank 74.3 deg/s), nothing late, the ball known
      late  the same limits: the plate begins 26 ms after the order, later by what it takes to lean until a ball at rest comes loose, and a part of the
            limits is kept back for the feedback (the numbers in RESERVE)
      hw    crank 150 deg/s (what ran clean on the machine), nothing late, the ball known
      mine  the bounds of today's planner, nothing late, the ball known: what the planner itself costs"""
import json, math, pickle, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cvxpy as cp
import numpy as np
from control import balltests

M = pickle.load(open(Path(__file__).parent / "machine.pkl", "rb"))
L = M["limits"]
MOST = 20  # orders of a run
H, N = 0.02, 70  # s, steps: the plan ends at rest after 1.4 s
OUT = 115.0
LATE_S = 0.026  # order to plate (plate-delay-1225: 19 + 7 ms)
RESERVE = {"accel": 400.0, "rate": 0.2, "tol": 3.0, "loose": 232.0}  # mm/s², share, mm, mm/s² (2.1 deg, the tennis ball)
CASES = {
    "now": dict(rate=1.0, snap=1.0),
    "late": dict(rate=1.0, snap=1.0, late=True),
    "hw": dict(rate=150 / 74.27, snap=0.6),
    "mine": dict(plan=(0.5, 0.4), snap=1.0),
}


class Planner:
    def __init__(self, rate=1.0, snap=1.0, late=False, plan=None):
        a_cap, self.late = float(L.rho[-1]), late
        rho, R = L.rho, L.rate * rate
        cut = np.array([1 - RESERVE["rate"], RESERVE["accel"], RESERVE["tol"]]) if late else np.array([1.0, 0.0, 0.0])
        self.tol, amax = 10.0 - cut[2], a_cap - cut[1]
        lines = [((R[i + 1] - R[i]) / (rho[i + 1] - rho[i]), R[i] - (R[i + 1] - R[i]) / (rho[i + 1] - rho[i]) * rho[i]) for i in range(1, len(rho) - 1)]
        if plan:
            amax, lines = plan[0] * a_cap, [(0.0, plan[1] * float(L.rate[-1]))]
        S = 2 * L.omega * float(L.rate[0]) * snap
        self.p0, self.v0, self.a0, self.to = (cp.Parameter(2) for _ in range(4))
        self.near = cp.Parameter(N)  # how far off step k + 1 may be
        a = cp.Variable((N + 1, 2)); j = (a[1:] - a[:-1]) / H
        # position and speed under a piecewise linear acceleration
        w1 = np.zeros((N + 1, N + 1)); w2 = np.zeros((N + 1, N + 1))
        for k in range(N):
            w1[k + 1] = w1[k]; w2[k + 1] = w2[k] + H * w1[k]
            w1[k + 1, k] += H / 2; w1[k + 1, k + 1] += H / 2
            w2[k + 1, k] += H * H / 3; w2[k + 1, k + 1] += H * H / 6
        t = np.arange(N + 1)[:, None] * H
        v = np.ones((N + 1, 1)) @ cp.reshape(self.v0, (1, 2), order="C") + w1 @ a
        p = np.ones((N + 1, 1)) @ cp.reshape(self.p0, (1, 2), order="C") + t @ cp.reshape(self.v0, (1, 2), order="C") + w2 @ a
        off = p[1:] - np.ones((N, 1)) @ cp.reshape(self.to, (1, 2), order="C")
        cons = [a[0] == self.a0, cp.norm(a[1:], axis=1) <= amax, v[N] == 0, a[N] == 0, off[N - 1] == 0,
                cp.norm(off, axis=1) <= self.near, cp.norm(p, axis=1) <= OUT, cp.norm(j[1:] - j[:-1], axis=1) <= S * H]
        big = cp.Variable(N + 1, nonneg=True)
        cons += [cp.norm(a, axis=1) <= big]
        for m, b in lines:
            cons += [cp.norm(j, axis=1) <= (1 - (cut[0] < 1) * RESERVE["rate"]) * (b + m * big[k_]) for k_ in (slice(0, N), slice(1, N + 1))]
        self.a, self.v, self.p = a, v, p
        self.prob = cp.Problem(cp.Minimize(cp.sum(cp.norm(off, axis=1)) * H), cons)

    def go(self, p, v, a, to):
        """(steps until within the tolerance for good, p, v, a at the knots), the least there is"""
        self.p0.value, self.v0.value, self.a0.value, self.to.value = p, v, a, np.asarray(to, float)
        best, lo, hi = None, 0, N
        while lo < hi:  # feasible at hi
            k = (lo + hi) // 2
            near = np.full(N, 1e3); near[k:] = self.tol
            self.near.value = near
            try:
                self.prob.solve(solver=cp.CLARABEL)
                ok = self.prob.status in ("optimal", "optimal_inaccurate")
            except cp.SolverError:
                ok = False
            if ok:
                hi, best = k, (k + 1, self.p.value.copy(), self.v.value.copy(), self.a.value.copy())
            else:
                lo = k + 1
        return best


def run(case, test, seed):
    pl = PL[case]
    prog = balltests.program(test, seed)
    p = v = a = np.zeros(2)
    out = []
    was = None  # the plan before, and how far into it
    ends = [t for t, _, _ in prog.targets[1:]] + [prog.secs]
    for (t0, x, y), t1 in list(zip(prog.targets, ends))[:MOST]:
        start, dead = p, 0.0
        if pl.late:
            dead = LATE_S + (RESERVE["loose"] / float(L.rate[0]) if np.hypot(*v) < 1 and np.hypot(*a) < 1 else 0.0)
            if was is not None:  # the old plan goes on for the dead time
                p, v, a = at(was[0], was[1] + dead)
        got = pl.go(p, v, a, (x, y))
        if got is None:
            out.append(dict(d=float(np.hypot(x - start[0], y - start[1])), settle=None, reach=None, end=None, bad=True)); p, v, a = np.array([x, y], float), np.zeros(2), np.zeros(2); was = None
            continue
        k, P, V, A = got
        T = t1 - t0
        q = np.linspace(0, T - dead, 400)
        pts = np.array([at((P, V, A), s)[0] for s in q])
        r = np.hypot(pts[:, 0] - x, pts[:, 1] - y)
        inside = r <= 10.0
        last = np.flatnonzero(~inside)
        settle = None if not inside[-1] else dead + (q[last[-1] + 1] if len(last) else 0.0)
        am = max(np.hypot(*at((P, V, A), s)[2]) for s in q[::8])
        out.append(dict(d=round(float(np.hypot(x - start[0], y - start[1])), 1), settle=settle, reach=float(dead + q[np.argmax(inside)]) if inside.any() else None,
                        end=round(float(r[-1]), 1), tilt=round(float(am / float(L.rho[-1])), 2), far=round(float(np.hypot(*pts.T).max()), 1)))
        was = ((P, V, A), T - dead)
        p, v, a = at(was[0], was[1])
    return dict(case=case, test=test, seed=seed, each=out)


def at(plan, s):
    P, V, A = plan
    if s >= N * H:
        return P[-1], np.zeros(2), np.zeros(2)
    k = int(s / H + 1e-9); u = s - k * H
    j = (A[k + 1] - A[k]) / H
    return P[k] + V[k] * u + A[k] * u * u / 2 + j * u**3 / 6, V[k] + A[k] * u + j * u * u / 2, A[k] + j * u


if __name__ == "__main__":
    case, levels, seeds = sys.argv[1:4]
    lo, _, hi = seeds.partition("-")
    PL = {case: Planner(**CASES[case])}
    for test in levels.split(","):
        for s in range(int(lo), int(hi or lo) + 1):
            print(json.dumps(run(case, test, s)), flush=True)
