"""How near legs 4 and 5 (every pair) come at the start whose stroke left the certified space (certway2.py: 1 of 304), at the start and along the stroke."""
import json, numpy as np
from core.paths import ASSETS
from kin.crank import CrankIK
from space.runtime import Space
MID, SG = (-135.785 + 115.138) / 2, np.array([1, -1, 1, -1, 1, -1], float)
ik = CrankIK(json.loads((ASSETS / "rig.json").read_text())); s = Space()
def near(p):
    P = s._platform(); r = P.solve(list(map(float, p))); c = s.sp.collider
    if not r.ok: return "does not close"
    st = c.placement.pose_state(r); R, t = c.placed(st); out = []
    for n in c.candidates(R, t, 12.0):
        i, k, kind, *_ = c.pairs[n]
        if kind != "leg-leg": continue
        d = c.distance(i, k, R, t, 12.0)[0]
        if d < 12: out.append((round(float(d), 2), c.names[i].replace("legs/", ""), c.names[k].replace("legs/", "")))
    return sorted(out)[:3]
for p0 in ([12.0, 8.4, 103.2, 4.6, -13.4, 20.9],):
    s.reset(); w = s.segment(p0); p0 = np.array(w.pose); q0 = np.degrees(np.radians(s.crank_deg())) * SG
    print("start", np.round(p0, 2).tolist(), "cranks", np.round(q0, 1).tolist(), near(p0), "report", s.report(p0).get("joints"))
    way = np.sign(MID - q0)
    for a in (0.25, 0.5, 0.75, 1.0):
        p = ik.forward(np.radians((q0 + way * a) * SG), p0)
        print(a, "deg:", np.round(p, 2).tolist(), "nearest", near(p)); s.reset(); s.segment(p0)
        c = s.check(p); print("     certified:", None if c is None else (c.get("text"), c.get("need"))); s.reset(); s.segment(p0)
# the least distance between legs any start of the certified space can lose over the stroke
rng = np.random.default_rng(7); worst = []
for _ in range(150):
    s.reset(); w = s.segment(rng.uniform([-60, -60, -60, -25, -25, -30.], [60, 60, 130, 25, 25, 30.])); p0 = np.array(w.pose); q0 = s.crank_deg() * SG
    a = near(p0)
    try: p = ik.forward(np.radians((q0 + np.sign(MID - q0)) * SG), p0)
    except ValueError as x: print("fk", x); continue
    b = near(p)
    if a and b and isinstance(b, list) and isinstance(a, list): worst.append((b[0][0], round(b[0][0] - a[0][0], 2), a[0], b[0]))
worst.sort(); print("least leg-leg distance after the stroke over 150 starts:"); [print("  ", x) for x in worst[:6]]; print("largest loss over the stroke", min(x[1] for x in worst), "mm")
