"""M8, the error budget per move, at the moment of peak velocity (u = ½: each leg's crank error peaks there, the roundtrip's own geometry).
Two parts of the error, mapped into ERR's metric (|Δc| + ρ·|Δangle|, mm):
 lag (coherent): a delay τ shifts every leg along the same path: Δp = FK(q + τ·q̇) − FK(q), the pose error of a pure delay of the platform.
 residual (per leg): each leg's lag-aligned error r_i = c_v·v_i + c_A·A_i (deg) as a corner box: the worst of the 64 sign patterns.
Total (uncompensated: lag + residual; compensated: residual only). The speed scale: a run's geometry at v (v_i = v·|to_i − th0_i|/max, A_i = |to_i − th0_i|)."""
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
S = sys.argv[1]
M = json.load(open(S + "/m8_answers.json"))
c = np.array(M["c"]); tau = M["tau_ms"] / 1000.0
ERR_E, RHO = 1.5, 150.0
ik = CrankIK(json.load(open(RIG))); HOME = np.array([0, 0, 30, 0, 0, 0], float)
SIGNS = np.array(list(itertools.product([-1.0, 1.0], repeat=6)))
runs = []
for f in sorted(glob.glob(S + "/wa/*.jsonl")) + sorted(glob.glob(S + "/wc/*.jsonl")):
    name = f.split("/")[-1][4:-6]
    L = [json.loads(l) for l in open(f)]
    h = next(x for x in L if x.get("kind") == "header")
    if "wc" in f.split("/")[-2]:
        info = next((r for r in json.load(open(S + "/wc_runs.json")) if r["run"] == name), None)
        if info is None or info["excluded"]:
            continue
    th0, to, dur = np.array(h["th0"], float), np.array(h["to"], float), float(h["dur"])
    d = to - th0
    if np.abs(d).max() < 5:
        continue
    runs.append(dict(run=name, src=f.split("/")[-2], th0=th0, d=d, T=dur, amax=np.abs(d).max()))
def metric(theta_deg, dq_rad):
    q = np.radians([th_q(i, theta_deg[i]) for i in range(6)])
    p0 = ik.forward(q, guess=HOME, chord=False)
    p1 = ik.forward(q + dq_rad, guess=p0, chord=False)
    d = p1 - p0
    return float(np.linalg.norm(d[:3]) + RHO * np.linalg.norm(np.radians(d[3:])))
def box(theta_deg, r_deg):
    q = np.radians([th_q(i, theta_deg[i]) for i in range(6)])
    p0 = ik.forward(q, guess=HOME, chord=False)
    worst = 0.0
    for s in SIGNS:
        d = ik.forward(q + np.radians(s * r_deg), guess=p0, chord=False) - p0
        worst = max(worst, np.linalg.norm(d[:3]) + RHO * np.linalg.norm(np.radians(d[3:])))
    return worst
def parts(run, v, lagged):
    """(lag metric, residual box metric, total) at the run's own geometry scaled to peak speed v (deg/s)."""
    scale = v / (np.pi * run["amax"] / run["T"])  # a cosine roundtrip's peak on the largest leg is π·A/T
    Ti = run["T"] / scale
    th_mid = run["th0"] + run["d"] / 2.0
    qdot = (np.pi / Ti) * run["d"] * np.pi / np.pi  # rad? keep deg/s here
    vi = np.abs(np.pi / Ti * run["d"])  # each leg's peak crank speed (deg/s)
    Ai = np.abs(run["d"])
    res = np.maximum(c[0] * vi + c[1] * Ai, 0.0)
    lag = 0.0
    if not lagged:
        q = np.radians([th_q(i, th_mid[i]) for i in range(6)])
        dq = np.radians(tau * (np.pi / Ti) * run["d"])  # τ·q̇ at the peak
        lag = metric(th_mid, dq)
    rb = box(th_mid, res)
    return lag, rb, lag + rb
print(f"{len(runs)} runs (W-A + valid W-C) with a roundtrip geometry")
print("at each speed (median over runs [p5, p95]), the ERR metric of the error budget (mm), and the share of ERR e = 1.5 mm:")
rows = {}
for v in (60, 150, 200, 250):
    L_, R_, T_, Tc_ = [], [], [], []
    for run in runs:
        l, rb, t = parts(run, v, False)
        L_.append(l); R_.append(rb); T_.append(t); Tc_.append(rb)
    L_, R_, T_, Tc_ = map(np.array, (L_, R_, T_, Tc_))
    rows[v] = dict(lag=L_.tolist(), res=R_.tolist(), total=T_.tolist())
    print(f"  v {v:3d}: lag {np.median(L_):6.2f} [{np.percentile(L_,5):5.2f},{np.percentile(L_,95):5.2f}]  residual-box {np.median(R_):6.2f} "
          f"[{np.percentile(R_,5):5.2f},{np.percentile(R_,95):5.2f}]  total {np.median(T_):6.2f} [{np.percentile(T_,5):5.2f},{np.percentile(T_,95):5.2f}] "
          f" (total/ERR {np.median(T_)/ERR_E:4.2f}; compensated/ERR {np.median(R_)/ERR_E:4.2f})")
json.dump(rows, open(S + "/m8_budget.json", "w"))
print("\nthe speed (deg/s) at which the budget reaches a slack s (mm), median over runs [p5, p95]:")
def v_of_slack(run, s, lagged):
    lo, hi = 1.0, 400.0
    if parts(run, hi, lagged)[2 if not lagged else 1] <= s:
        return np.nan
    for _ in range(25):
        mid = (lo + hi) / 2
        val = parts(run, mid, lagged)[2 if not lagged else 1]
        lo, hi = (mid, hi) if val <= s else (lo, mid)
    return lo
for s in (0.5, 1.0, 1.5):
    for lagged in (False, True):
        vv = np.array([v_of_slack(r, s, lagged) for r in runs]); ok = vv[~np.isnan(vv)]
        print(f"  s {s} mm, {'compensated' if lagged else 'uncompensated'}: v {np.median(ok):6.1f} [{np.percentile(ok,5):6.1f}, {np.percentile(ok,95):6.1f}]  (n {len(ok)}/{len(vv)})")
