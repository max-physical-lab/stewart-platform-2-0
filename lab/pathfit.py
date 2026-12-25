"""The motion nearest to a path (least squares, the whole program at once) that the plate can give: within the tilt's cap, its speed (falling toward the
cone's edge) and its acceleration. Solved once, before the run, as the path is known ahead.
    uv run --with cvxpy --with clarabel python lab/pathfit.py LEVELS [SEED]"""
import math, pickle, sys, time
from pathlib import Path as File
sys.path.insert(0, str(File(__file__).resolve().parent.parent))
import numpy as np
from control.reference import Path

H = 0.02


def fit(path, L, keep=0.0, part=1.0, fast=1.0):
    """(ts, p, v, a) at every H of the path"""
    import cvxpy as cp
    import scipy.sparse as sp
    n = round(path.duration / H)
    ts = np.arange(n + 1) * H
    ref = path.at(ts, kicked=False)[0]
    P, V, A = (cp.Variable((n + 1, 2)) for _ in range(3))
    big = cp.Variable(n + 1, nonneg=True)
    J = (A[1:] - A[:-1]) / H
    rho, R = L.rho, L.rate * fast * part
    cap = float(rho[-1]) - keep
    cons = [P[0] == ref[0], V[0] == 0, A[0] == 0, V[n] == 0, A[n] == 0, V[1:] == V[:-1] + H / 2 * (A[1:] + A[:-1]),
            P[1:] == P[:-1] + H * V[:-1] + H * H * (A[:-1] / 3 + A[1:] / 6), cp.norm(A, axis=1) <= big, big <= cap,
            cp.norm(J[1:] - J[:-1], axis=1) <= 2 * L.omega * float(L.rate[0]) * H, cp.norm(P, axis=1) <= 110.0]
    speed = cp.norm(J, axis=1)
    for i in range(1, len(rho) - 1):
        m = (R[i + 1] - R[i]) / (rho[i + 1] - rho[i]); b = R[i] - m * rho[i] + m * keep
        cons += [speed <= b + m * big[:-1], speed <= b + m * big[1:]]
    prob = cp.Problem(cp.Minimize(cp.sum_squares(P - ref) + 1e-9 * cp.sum(big)), cons)
    prob.solve(solver=cp.CLARABEL)
    return ts, P.value, V.value, A.value


class Fitted(Path):
    """A path given by its samples (`fit`), read as cubic pieces, and its pushes as they were told on top."""

    @classmethod
    def of(cls, path, samples):
        self = object.__new__(cls)
        for f in ("terms", "lap", "ramp", "duration", "changes", "kicks"):
            object.__setattr__(self, f, getattr(path, f))
        object.__setattr__(self, "s", samples)
        object.__setattr__(self, "told", path)
        return self

    def at(self, tau, kicked=True):
        ts, P, V, A = self.s
        t = np.clip(np.asarray(tau, float), 0.0, self.duration)
        k = np.minimum((t / H).astype(int), len(ts) - 2)
        u = (t - k * H)[..., None]
        j = (A[k + 1] - A[k]) / H
        out = P[k] + V[k] * u + A[k] * u * u / 2 + j * u**3 / 6, V[k] + A[k] * u + j * u * u / 2, A[k] + j * u
        if not (kicked and self.kicks):
            return out
        return tuple(o + x - y for o, x, y in zip(out, self.told.at(tau), self.told.at(tau, kicked=False)))


if __name__ == "__main__":
    from control import balltests
    L = pickle.load(open(File(__file__).parent / "machine.pkl", "rb"))["limits"]
    for lv in sys.argv[1].split(","):
        p = balltests.program(lv, int(sys.argv[2]) if len(sys.argv) > 2 else 0).path
        row = []
        for kw in (dict(), dict(keep=400.0, part=0.8), dict(fast=150 / 74.27)):
            t0 = time.time(); ts, P, V, A = fit(p, L, **kw)
            e = np.hypot(*(P - p.at(ts)[0]).T)
            row.append(f"rms {math.sqrt((e**2).mean()):5.1f} max {e.max():5.1f} ({time.time() - t0:.1f} s)")
        print(lv, " | ".join(row), flush=True)
