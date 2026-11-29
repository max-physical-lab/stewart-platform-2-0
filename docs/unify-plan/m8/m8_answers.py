import json, sys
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
ERR_E, ERR_RHO = 1.5, 150.0
R = json.load(open(S + "/m8_rows.json"))
run = np.array([r["run"] for r in R]); v = np.array([r["v"] for r in R]); A = np.array([r["amp"] for r in R])
res = np.array([r["res"] for r in R]); lag = np.array([r["lag"] for r in R])
# residual model: res = c_v·v + c_A·A (A = the leg's excursion, deg), cluster bootstrap by run
X = np.column_stack([v, A])
c, *_ = np.linalg.lstsq(X, res, rcond=None)
runs = np.unique(run); rng = np.random.default_rng(2); BS = []
for _ in range(500):
    pick = rng.choice(runs, len(runs), replace=True)
    idx = np.concatenate([np.flatnonzero(run == r) for r in pick])
    BS.append(np.linalg.lstsq(X[idx], res[idx], rcond=None)[0])
BS = np.array(BS); lo, hi = np.percentile(BS, 2.5, 0), np.percentile(BS, 97.5, 0)
pred = X @ c; e = res - pred
print(f"residual model res = c_v·v + c_A·A: c_v {c[0]:.5f} [{lo[0]:.5f}, {hi[0]:.5f}] deg/(deg/s)  c_A {c[1]:.5f} [{lo[1]:.5f}, {hi[1]:.5f}] deg/deg")
print(f"  in-sample RMSE {np.sqrt(np.mean(e**2)):.3f} deg (residual per leg, median res {np.median(res):.2f})")
# lag part: per-leg lag τ (median over legs) × v; check the lag is not speed-dependent
tau = float(np.median(lag)) / 1000.0
print(f"  lag τ median {np.median(lag):.1f} ms, IQR [{np.percentile(lag,25):.1f}, {np.percentile(lag,75):.1f}], vs speed: " +
      ", ".join(f"{s}: {np.median(lag[np.abs(v-s)<=20]):.1f} ms" for s in (60, 150, 200, 250)))
# Jacobian: ERR's metric per 1° crank error, each leg, at the rest configuration and at each run's extreme
ik = CrankIK(json.load(open(RIG))); rho = ERR_RHO
home = np.array([0, 0, 30, 0, 0, 0], float)
def metric(theta):
    q = np.radians([th_q(i, theta[i]) for i in range(6)])
    p0 = ik.forward(q, guess=home, chord=False)
    m = []
    for i in range(6):
        dq = np.zeros(6); dq[i] = np.radians(1.0)
        d = ik.forward(q + dq, guess=p0, chord=False) - p0
        m.append(float(np.linalg.norm(d[:3]) + rho * np.linalg.norm(np.radians(d[3:]))))
    return np.array(m), p0
m_rest, p_rest = metric(np.full(6, 16.0))
print("\nERR metric at rest (16°): mm per 1° crank error per leg", np.round(m_rest, 2).tolist(), " pose", np.round(p_rest, 1).tolist())
# at each W-C/W-A roundtrip extreme (all legs at 'to'), the configuration the run went to
extremes = []
for r in json.load(open(S + "/wc_runs.json")) + [{"run": x, "excluded": None} for x in []]:
    pass
import glob, os
for f in sorted(glob.glob(S + "/wa/*.jsonl")) + sorted(glob.glob(S + "/wc/*.jsonl")):
    L = [json.loads(l) for l in open(f)]
    h = next(x for x in L if x.get("kind") == "header")
    extremes.append(np.array(h["to"], float))
MS = []; EXT_OK = 0
for th in extremes:
    try:
        m, _ = metric(th); MS.append(m); EXT_OK += 1
    except Exception:
        pass
MS = np.array(MS)
print(f"at the {EXT_OK} roundtrip extremes (of {len(extremes)}): per-leg metric median {np.median(MS):.2f} [p5 {np.percentile(MS,5):.2f}, p95 {np.percentile(MS,95):.2f}] mm/deg; worst-leg median {np.median(MS.max(1)):.2f}")
json.dump({"c": c.tolist(), "lo": lo.tolist(), "hi": hi.tolist(), "tau_ms": float(np.median(lag)), "m_rest": m_rest.tolist(),
           "m_ext": MS.tolist()}, open(S + "/m8_answers.json", "w"), indent=1)
