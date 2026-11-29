import itertools, json, sys, glob
import numpy as np
import os
# the rig the certificate and the Master use: felix's web/assets/rig.json (crank 108.6 mm, the built hardware; the CAD rig at 68.8 mm
# cannot solve the wc.json poses). Set RIG to that file.
RIG = os.environ.get("RIG")
if not RIG:  # X64: the rig must be the one the certificate uses (felix's web/assets/rig.json); never a local fallback
    raise SystemExit("set RIG to felix's web/assets/rig.json (X64: the local web/assets is stale)")
from balance.kin import CrankIK
from host.crankrig.crankmap import th_q
from space.error import ERR
S = sys.argv[1]; RHO = ERR["rho"]
ik = CrankIK(json.load(open(RIG))); HOME = np.array([0, 0, 30, 0, 0, 0], float)
SG = np.array(list(itertools.product([-1.0, 1.0], repeat=6)))
def metric(d): return np.linalg.norm(d[..., :3], axis=-1) + RHO * np.linalg.norm(np.radians(d[..., 3:]), axis=-1)
def box(th, r):
    q = np.radians([th_q(i, th[i]) for i in range(6)]); p0 = ik.forward(q, guess=HOME, chord=False)
    return max(float(metric(ik.forward(q + np.radians(s * r), guess=p0, chord=False) - p0)) for s in SG)
M = json.load(open(S + "/m8_answers.json")); CV, CA = M["c"]
K = float(json.load(open(S + "/m8_final.json")).get("k", 0.718))  # placeholder, recomputed below
V = json.load(open(S + "/m8_variants.json"))["resid_only"]
O = json.load(open(S + "/m8_off.json"))
MAP = json.load(open(S + "/wc_map.json"))
e = np.array([o["e_off"] for o in O]); p = np.array(V)
K = float(np.exp(np.mean(np.log(e / p))))
SL = {"x+": 6.1, "y+": 7.7, "z+": 6.6, "pitch+": 6.5, "yaw+": 5.5, "roll+": 6.3}
print(f"k (resid-only, all runs) = {K:.3f}")
print("per axis at 250 (W-C): measured e_off median/max vs k·box, and the speed where k·box = local slack (Master's), at the axis's own mid config and excursion")
for ax, sl in SL.items():
    idx = [i for i, o in enumerate(O) if o["src"] == "wc" and o["speed"] == 250 and MAP.get(o["run"], {}).get("axis") == ax]
    if not idx: continue
    ee = np.array([O[i]["e_off"] for i in idx]); pp = np.array([p[i] for i in idx])
    # the axis's own geometry: its first W-C 250 run
    o = O[idx[0]]
    f = glob.glob(f"{S}/wc/*{o['run']}.jsonl")[0]
    h = next(json.loads(l) for l in open(f) if '"header"' in l)
    th0, to = np.array(h["th0"], float), np.array(h["to"], float); mid = th0 + (to - th0) / 2; A = np.abs(to - th0)
    def pred(v): return K * box(mid, CV * v + CA * A)  # the mid config and A from this run
    lo, hi = 1.0, 500.0
    if pred(hi) <= sl: vstar = float("nan")
    else:
        for _ in range(30):
            m = (lo + hi) / 2; lo, hi = (m, hi) if pred(m) <= sl else (lo, m)
        vstar = lo
    print(f"  {ax:7s} e_off median {np.median(ee):.2f} max {ee.max():.2f} (n {len(ee)}); k·box at 250 {pred(250):.2f} mm; slack {sl}; v* where k·box = slack: {vstar:.0f} deg/s")
