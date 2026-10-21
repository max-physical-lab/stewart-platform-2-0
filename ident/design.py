"""Which Balance bases (x, y, z, yaw; level) pin the zero error best: greedy A-optimal over the *certified* candidates
(docs/bringup.md §2). `uv run python -m ident.design` (the space check builds the engine: lane) prints the order that
`calibrate.PLAN` carries; a prefix of it is the best that many holds."""

from __future__ import annotations

import json

import numpy as np

from balance.kin import CrankIK

from . import calibrate as C
from .homing import H, Homing

SD = np.radians(0.03)
GRID = dict(x=(-30, -15, 0, 15, 30), y=(-30, -15, 0, 15, 30), z=(-25, -10, 5, 20, 40), yaw=(-20, 0, 20))  # home-relative mm, deg
TESTS = [*C.TESTS, *(C.HOME + d for d in ([30, 30, 0, 0, 0, 0], [-30, -30, 20, 0, 0, 0], [0, 0, 25, 8, 8, 0],
                                          [0, 0, -20, -10, -10, 15], [20, -20, 10, 12, -8, -18]))]
SCALE = np.diag([1, 1, 1, 10, 10, 10.0])  # 0.1° counts as 1 mm


class Design:
    def __init__(self, ik: CrankIK):
        self.h, self.z0 = Homing(ik), np.zeros(6)
        self.P0 = np.eye(6) / 0.03 ** 2
        self.JT = [SCALE @ self._jac(lambda zz, sp=sp: self.h.stands(sp, zz) - sp) for sp in TESTS]

    def _jac(self, f) -> np.ndarray:
        return np.stack([(f(self.z0 + H * e) - f(self.z0 - H * e)) / (2 * H) for e in np.eye(6)], 1)

    def row(self, base) -> np.ndarray:
        sp = self.h.level_setpoint(base, self.z0)
        return self._jac(lambda zz: self.h.normal(sp, zz)) / SD

    def cost(self, A) -> float:
        cov = np.linalg.inv(A)
        return float(np.mean([np.trace(J @ cov @ J.T) for J in self.JT]))


def candidates(space) -> list:
    """The grid's poses the host would certify (twin.space.Space.check is None: inside the motion space with the error ball)."""
    out = []
    for x in GRID["x"]:
        for y in GRID["y"]:
            for z in GRID["z"]:
                for yw in GRID["yaw"]:
                    b = C.HOME + np.array([x, y, z, 0, 0, yw], float)
                    space.reset()
                    if space.check(b) is None:
                        out.append(b)
    return out


def greedy(d: Design, cands: list, n: int = 14) -> list[tuple[int, float]]:
    rows, ok = [], []
    for i, b in enumerate(cands):
        try:
            rows.append(d.row(b))
            ok.append(i)
        except ValueError:  # no forward solution
            pass
    A, order, used = d.P0.copy(), [], set()
    for _ in range(n):  # a base once: a repeat would repeat its placement bias (the rolling dead band), not average it
        k = min((j for j in range(len(ok)) if j not in used), key=lambda j: d.cost(A + rows[j].T @ rows[j]))
        used.add(k)
        A = A + rows[k].T @ rows[k]
        order.append((ok[k], d.cost(A)))
    return order


if __name__ == "__main__":
    from twin.space import Space
    d = Design(CrankIK(json.load(open("web/assets/rig.json"))))
    cands = candidates(Space())
    print(len(cands), "certified candidates of", np.prod([len(v) for v in GRID.values()]))
    print("current PLAN[:7] / [:14] / home only:", [round(d.cost(d.P0 + sum(d.row(b).T @ d.row(b) for b in bs)), 4)
                                                   for bs in (C.BASES, C.PLAN, [C.HOME])])
    for k, (i, c) in enumerate(greedy(d, cands), 1):
        print(k, "base", np.round(cands[i] - C.HOME, 0).tolist(), "cost %.4f (rms mm-equivalent %.3f)" % (c, np.sqrt(c / 6)))
