"""study: which Balance bases (x, y, z, yaw; level) pin the zero error best — greedy A-optimal over candidates."""
import itertools, json, numpy as np
from balance.kin import CrankIK
from ident.homing import Homing, H
from ident import calibrate as C
ik = CrankIK(json.load(open("web/assets/rig.json")))
h = Homing(ik)
SD = np.radians(0.03)
z0 = np.zeros(6)
TESTS = list(C.TESTS) + [C.HOME + d for d in ([30, 30, 0, 0, 0, 0], [-30, -30, 20, 0, 0, 0], [0, 0, 25, 8, 8, 0], [0, 0, -20, -10, -10, 15], [20, -20, 10, 12, -8, -18])]
def jac_row(sp):
    f = lambda zz: h.normal(sp, zz)
    return np.stack([(f(z0 + H * e) - f(z0 - H * e)) / (2 * H) for e in np.eye(6)], 1) / SD
def pose_jac(sp):
    f = lambda zz: h.stands(sp, zz) - sp
    return np.stack([(f(z0 + H * e) - f(z0 - H * e)) / (2 * H) for e in np.eye(6)], 1)
P0 = np.eye(6) / 0.03 ** 2
JT = [pose_jac(sp) for sp in TESTS]
scale = np.array([1, 1, 1, 10, 10, 10.0])  # 0.1° counts as 1 mm
def cost(A):
    cov = np.linalg.inv(A)
    return float(np.mean([np.trace((np.diag(scale) @ J) @ cov @ (np.diag(scale) @ J).T) for J in JT]))
def rows_of(bases):
    return [jac_row(h.level_setpoint(b, z0)) for b in bases]
def info(rows): return P0 + sum(r.T @ r for r in rows)
cands = [C.HOME + np.array([x, y, zz, 0, 0, yw]) for x in (-30, 0, 30) for y in (-30, 0, 30) for zz in (-25, 0, 40) for yw in (-20, 0, 20)]
good = []
for b in cands:
    try:
        good.append((b, jac_row(h.level_setpoint(b, z0))))
    except ValueError:
        pass
cands, cand_rows = [b for b, _ in good], [r for _, r in good]
print(len(cands), "reachable candidates")
print("current 7:", cost(info(rows_of(C.BASES))), "current 5:", cost(info(rows_of([C.BASES[i] for i in C.FAST]))), "home only:", cost(info(rows_of([C.HOME]))))
chosen = []; A = P0.copy()
for k in range(10):
    best = min(range(len(cands)), key=lambda i: cost(A + cand_rows[i].T @ cand_rows[i]))
    chosen.append(best); A = A + cand_rows[best].T @ cand_rows[best]
    print(k + 1, "base", np.round(cands[best] - C.HOME, 0).tolist(), "cost %.4f (rms mm-equivalent %.3f)" % (cost(A), np.sqrt(cost(A) / 6)))
