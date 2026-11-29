"""T1 by inverse dynamics (the coordinator's (a)): the smooth torque each run's measured θ(t) asks of each drive, against the plan's
acceleration ceiling (host/plan.py budget: a_max = TORQUE_SHARE·amax, per_torque). Per run and leg: q̈ from the readback (49-point SG, 61 ms),
q̇ likewise; τ = M(q)q̈ + h(q,q̇) + g(q) from Dynamics.model (the rig's MuJoCo model); motor acceleration = per_torque·|τ|, share = that over a_max.
This is the smooth part only: the chatter (the staircase of the stream's steps) is below the tick and is not in θ(t)."""
import glob, json, os, sys
import numpy as np
from scipy.signal import savgol_filter
from host.dynamics import Dynamics
from host.plan import budget
from host.crankrig.crankmap import th_q
S = sys.argv[1]; RIG = os.environ["RIG"]
from pathlib import Path
XML = os.environ.get('XML')
if not (RIG and XML):  # X64: felix's rig and its MuJoCo model, never the local web/assets
    raise SystemExit('set RIG (felix web/assets/rig.json) and XML (felix web/assets/stewart.xml)')
rig = json.load(open(RIG)); dyn = Dynamics(rig, xml=Path(XML))
B = budget(dyn, 800.0)
print(f"budget: per_torque {B.per_torque:.4g}, a_max {B.a_max:.4g} rad/s², chatter {B.chatter:.4g}")
def q_of(th): return np.radians([th_q(i, th[i]) for i in range(6)])
O = {o["run"]: o for o in json.load(open(S + "/m8_off.json"))}
MAP = json.load(open(S + "/wc_map.json"))
rows = []
for name, o in O.items():
    if o["src"] != "wc" or o["speed"] != 250: continue
    f = [p for p in glob.glob(f"{S}/wc/*{name}.jsonl")][0]
    L = [json.loads(l) for l in open(f)]
    h = next(x for x in L if x.get("kind") == "header")
    tk = [x for x in L if x.get("kind") == "tick" and "theta_read" in x]
    t = np.array([x["t"] for x in tk]); a = np.array([x["theta_cmd"] for x in tk])
    tg = np.arange(t[0], t[-1], 1 / 200.0)
    ag = np.stack([np.interp(tg, t, a[:, i]) for i in range(6)], 1)
    qd = savgol_filter(ag, 49, 2, deriv=1, delta=1 / 200.0, axis=0)
    qdd = savgol_filter(ag, 49, 2, deriv=2, delta=1 / 200.0, axis=0)
    shares = []
    g = np.array([0, 0, 32.5, 0, 0, 0], float)  # the pose from the crank angles (FK chained from home)
    for k in range(0, len(tg), 4):
        q = q_of(ag[k]); qd_c = np.radians(qd[k]); qdd_c = np.radians(qdd[k])
        g = dyn.ik.forward(q, guess=g, chord=False)
        m = dyn.model(g, qd_c)
        tau = m["M"] @ qdd_c + m["h"] + m["g"]
        shares.append(np.abs(B.per_torque * tau) / B.a_max)
    shares = np.array(shares)
    rows.append(dict(run=name, axis=MAP.get(name, {}).get("axis"), share_max=float(shares.max()), share_p99=float(np.percentile(shares, 99)),
                     share_leg_max=shares.max(0).tolist()))
    print(f"{rows[-1]['axis']:6s} {name[-6:]} smooth share of a_max: max {shares.max():.3f}, p99 {np.percentile(shares,99):.3f}", flush=True)
json.dump(rows, open(S + "/m8_inv.json", "w"))
