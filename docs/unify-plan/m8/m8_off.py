"""M8 v2: the off-path error (errslack.py's definition) per run, measured by FK and predicted per leg.
Measured: FK(read_t) vs FK(cmd_{t−d}) with ONE common delay d (the lag along the path is on the certified path: optimised per run, 0–30 ms,
1 ms step); e_off = max over the run's ticks of ERR's metric |Δxyz| + ρ·|Δangle| (pose origin = the rotation center, as errslack).
Predicted (per run, at the peak-velocity configuration θ_mid = th0 + (to − th0)/2): a corner box over the legs with
r_i = |τ_i − d|·v_i/1000 (the differential lag: that leg's extra delay, times its peak speed) + c_v·v_i + c_A·A_i (the residual, lag removed)."""
import glob, itertools, json, sys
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
S = sys.argv[1]
RHO = ERR["rho"]
ik = CrankIK(json.load(open(RIG)))
HOME = np.array([0, 0, 30, 0, 0, 0], float)
def itertools_signs():
    return np.array(list(itertools.product([-1.0, 1.0], repeat=6)))
def q_of(th): return np.radians([th_q(i, th[i]) for i in range(6)])
def metric(d): return np.linalg.norm(d[..., :3], axis=-1) + RHO * np.linalg.norm(np.radians(d[..., 3:]), axis=-1)
M = json.load(open(S + "/m8_answers.json")); CV, CA = M["c"]
rows = json.load(open(S + "/m8_rows.json"))
legrow = {}
for r in rows:
    legrow.setdefault(r["run"], {})[r["leg"]] = r
wc_runs = {r["run"]: r for r in json.load(open(S + "/wc_runs.json"))}
out = []
for d_ in ("wa", "wc"):
    for f in sorted(glob.glob(f"{S}/{d_}/*.jsonl")):
        name = f.split("/")[-1][4:-6]
        if d_ == "wc" and (name not in wc_runs or wc_runs[name]["excluded"]):
            continue
        if name not in legrow:
            continue
        L = [json.loads(l) for l in open(f)]
        h = next(x for x in L if x.get("kind") == "header")
        tk = [x for x in L if x.get("kind") == "tick" and "theta_read" in x]
        t = np.array([x["t"] for x in tk]); c = np.array([x["theta_cmd"] for x in tk]); a = np.array([x["theta_read"] for x in tk])
        th0, to = np.array(h["th0"], float), np.array(h["to"], float)
        # FK of the read at each tick, and of the command, once
        g = np.zeros(6); pr = []
        for x in a: g = ik.forward(q_of(x), guess=g, chord=False); pr.append(g.copy())
        g = np.zeros(6); pc = []
        for x in c: g = ik.forward(q_of(x), guess=g, chord=False); pc.append(g.copy())
        pr, pc = np.array(pr), np.array(pc)
        def e_at(dms):
            ref = np.stack([np.interp(t - dms / 1e3, t, pc[:, j]) for j in range(6)], 1)
            return float(metric(pr - ref).max())
        ds = np.arange(0, 31)
        vals = [e_at(x) for x in ds]
        dstar = int(ds[int(np.argmin(vals))]); e_off = float(min(vals))
        e_raw = e_at(0)
        # the prediction at the peak-velocity configuration
        lr = legrow[name]
        legs = sorted(lr)
        tau_c = dstar
        r = np.zeros(6)
        for i in legs:
            li = lr[i]
            r[i] = abs(li["lag"] - tau_c) / 1000.0 * li["v"] + CV * li["v"] + CA * li["amp"]
        mid = th0 + (to - th0) / 2.0
        q = q_of(mid); p0 = ik.forward(q, guess=HOME, chord=False)
        worst = 0.0
        for s in itertools_signs():
            dq = np.radians(s * r)
            worst = max(worst, float(metric(ik.forward(q + dq, guess=p0, chord=False) - p0)))
        vmax = max(lr[i]["v"] for i in legs)
        out.append(dict(run=name, src=d_, speed=round(vmax / 50) * 50, vmax=vmax, dstar=dstar, e_off=e_off, e_raw=e_raw, pred=worst,
                        tau=[lr[i]["lag"] for i in legs], legs=legs))
        print(f"{d_} {name} v {vmax:6.1f} d* {dstar:2d} ms  e_off {e_off:6.2f}  raw {e_raw:6.2f}  pred {worst:6.2f}", flush=True)
json.dump(out, open(S + "/m8_off.json", "w"), indent=1)
