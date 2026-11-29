import itertools, json, sys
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
rows = json.load(open(S + "/m8_rows.json")); legrow = {}
for r in rows: legrow.setdefault(r["run"], {})[r["leg"]] = r
O = json.load(open(S + "/m8_off.json"))
V = {"full": [], "resid_only": [], "difflag_only": []}
for o in O:
    lr = legrow[o["run"]]; legs = sorted(lr); dstar = o["dstar"]
    # the geometry of this run at its peak-velocity configuration
    f = [p for p in __import__("glob").glob(S + f"/{o['src']}/*{o['run']}.jsonl")][0]
    h = next(json.loads(l) for l in open(f) if '"header"' in l)
    th0, to = np.array(h["th0"], float), np.array(h["to"], float); mid = th0 + (to - th0) / 2
    dl = np.zeros(6); rs = np.zeros(6)
    for i in legs:
        li = lr[i]
        dl[i] = abs(li["lag"] - dstar) / 1000.0 * li["v"]
        rs[i] = CV * li["v"] + CA * li["amp"]
    V["full"].append(box(mid, dl + rs)); V["resid_only"].append(box(mid, rs)); V["difflag_only"].append(box(mid, dl))
e = np.array([o["e_off"] for o in O]); sp = np.array([o["speed"] for o in O])
for k, p in V.items():
    p = np.array(p); ratio = e / p
    k_fit = float(np.exp(np.mean(np.log(e / p))))  # scale in log space (geometric)
    lr = np.log(e) - np.log(p * k_fit)
    hold = sp == 250
    k_hold = float(np.exp(np.mean(np.log(e[~hold] / p[~hold]))))
    err_hold = np.log(e[hold]) - np.log(p[hold] * k_hold)
    print(f"{k:12s} e_off/pred median {np.median(ratio):.3f} (IQR {np.percentile(ratio,25):.3f}–{np.percentile(ratio,75):.3f}); "
          f"scale k {k_fit:.3f}; log-RMSE {np.sqrt(np.mean(lr**2)):.3f}; holdout 250 (k from ≤200): median |err| {np.exp(np.median(np.abs(err_hold))):.3f}×")
json.dump({k: list(map(float, v)) for k, v in V.items()}, open(S + "/m8_variants.json", "w"))
