"""Which part of the off-path error is differential lag: FK of the read vs FK of the command with (a) one common delay (errslack's),
(b) each leg's own delay τ_i (the per-leg lag-aligned shift: what is left is the residual + the lag fit's own noise)."""
import json, glob, sys
import numpy as np
import os
# the rig the certificate and the Master use: felix's web/assets/rig.json (crank 108.6 mm, the built hardware; the CAD rig at 68.8 mm
# cannot solve the wc.json poses). Set RIG to that file.
RIG = os.environ.get("RIG")
if not RIG:  # X64: the rig must be the one the certificate uses (felix's web/assets/rig.json); never a local fallback
    raise SystemExit("set RIG to felix's web/assets/rig.json (X64: the local web/assets is stale)")
from balance.kin import CrankIK
from space.error import ERR
S = sys.argv[1]; RHO = ERR["rho"]
ik = CrankIK(json.load(open(RIG)))
from host.crankrig.crankmap import th_q
def q_of(th): return np.radians([th_q(i, th[i]) for i in range(6)])
def metric(d): return np.linalg.norm(d[..., :3], axis=-1) + RHO * np.linalg.norm(np.radians(d[..., 3:]), axis=-1)
rows = json.load(open(S + "/m8_rows.json")); legrow = {}
for r in rows: legrow.setdefault(r["run"], {})[r["leg"]] = r
O = {o["run"]: o for o in json.load(open(S + "/m8_off.json"))}
res = []
for name, o in O.items():
    f = glob.glob(f"{S}/{o['src']}/*{name}.jsonl")[0]
    L = [json.loads(l) for l in open(f)]
    tk = [x for x in L if x.get("kind") == "tick" and "theta_read" in x]
    t = np.array([x["t"] for x in tk]); c = np.array([x["theta_cmd"] for x in tk]); a = np.array([x["theta_read"] for x in tk])
    g = np.zeros(6); pr = []
    for x in a: g = ik.forward(q_of(x), guess=g, chord=False); pr.append(g.copy())
    g = np.zeros(6); pc = []
    for x in c: g = ik.forward(q_of(x), guess=g, chord=False); pc.append(g.copy())
    pr, pc = np.array(pr), np.array(pc)
    # per-leg shifted command: each leg its own τ_i (legs not moving keep their value)
    lr = legrow[name]
    tau = np.array([lr[i]["lag"] if i in lr else o["dstar"] for i in range(6)])
    cs = np.stack([np.interp(t - tau[j] / 1e3, t, c[:, j]) for j in range(6)], 1)
    g = np.zeros(6); ps = []
    for x in cs: g = ik.forward(q_of(x), guess=g, chord=False); ps.append(g.copy())
    ps = np.array(ps)
    e_perleg = float(metric(pr - ps).max())
    res.append(dict(run=name, src=o["src"], speed=o["speed"], e_common=o["e_off"], e_perleg=e_perleg, dstar=o["dstar"], tau=tau.tolist()))
    print(f"{o['src']} {name} v {o['vmax']:6.1f}  common {o['e_off']:5.2f}  per-leg {e_perleg:5.2f}  tau {np.round(tau,1).tolist()}", flush=True)
json.dump(res, open(S + "/m8_perleg.json", "w"), indent=1)
for sp in (60, 150, 200, 250):
    g = [r for r in res if r["speed"] == sp]
    if g: print(f"speed {sp}: common median {np.median([r['e_common'] for r in g]):.2f}  per-leg median {np.median([r['e_perleg'] for r in g]):.2f}  n {len(g)}")
