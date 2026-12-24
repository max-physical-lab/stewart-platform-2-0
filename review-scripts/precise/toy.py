"""Point to point in the filter's own world: none / known / learnt / wrong resistance (lab)."""
import sys, numpy as np, control.estimator as E, control.balancer as B, tests.ball_box as X
from control.reference import path
K, DT = X.K, X.DT
class Told(E.BallKF):
    def __init__(s, r): super().__init__(K); s.roll = r
    def _learn_roll(s, x, dt): pass
def res(gate):
    lo, hi = gate
    def f(v, roll):
        s = np.hypot(v[0], v[1])
        return np.zeros(2) if s <= lo or roll == 0 else np.asarray(v, float) * (-roll * min(1.0, (s - lo) / (hi - lo)) / s)
    return f
KF = {"none": lambda r: E.BallKF(K, E.KFSpec(roll_max=0.)), "known": lambda r: Told(r), "learnt": lambda r: E.BallKF(K), "x.5": lambda r: Told(.5 * r), "x2": lambda r: Told(2 * r)}
GATE = {"30-60 both": ((30, 60), (30, 60)), "ff 0-10": ((30, 60), (0, 10)), "both 0-10": ((0, 10), (0, 10)), "both 10-30": ((10, 30), (10, 30))}
targets = [(0.5 + 1.5 * n, (-80.0 * (-1) ** n, 0.0)) for n in range(6)]
way = path("circle", 80.0, 2.5, 1.5, 12.0)
for late in (0.015, 0.04):
  for lean in (0.0, 120.0):
    for roll in (0.0, 40.0, 113.0, 300.0):
        for g, (gk, gl) in GATE.items():
            E.resistance = res(gk); B.resistance = res(gl); row = []
            for n, mk in KF.items():
                if (n == "none" and g != "30-60 both") or (g != "30-60 both" and n in ("x.5", "x2")) or (roll == 0 and n in ("known", "x.5", "x2")): continue
                kw = dict(roll=roll, late=late, load=lambda t: np.array([0.0, lean]))
                p, _, _ = X.run(9.5, targets=targets, kf=mk(roll), **kw)
                end = [np.hypot(*(p[round((t + 1.4) / DT)] - xy)) for t, xy in targets]; mid = [np.hypot(*(p[round((t + .9) / DT)] - xy)) for t, xy in targets]
                q, _, _ = X.run(12.0, path=way, kf=(k := mk(roll)), **kw); r = np.hypot(*(q - way.at(np.arange(len(q)) * DT)[0]).T)[3200:-1200]
                row.append(f"{n} end {np.mean(end):.1f}/{max(end):.1f} .9s {np.mean(mid):.1f}/{max(mid):.1f} F {np.sqrt((r**2).mean()):.1f}/{r.max():.1f} ({k.roll:.0f})")
            print(f"late {1e3*late:.0f} lean {lean:.0f} roll {roll:.0f} {g:11s}", " | ".join(row), flush=True)
