"""Every branch of the law under made-up estimates: cone, crank speed, the guard's acceleration."""
import math, sys, numpy as np, time
from control.balancer import Balancer
from control.reference import Path
from host.safety.accel import A_PLAN, V_BALANCE, guard_readings
from hw.ball import BALLS
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant
ball = sys.argv[1] if len(sys.argv) > 1 else "golf"
p = Plant(ball); ik = CrankIK(p.rig); k = p.ball.k
worst = dict(v=0.0, acc=0.0, a=0.0, stall=0.0)
branches = {}
T0=time.time()
for seed in range(24):
    rng = np.random.default_rng(seed)
    b = Balancer(k, pivot(p), p.tilt_cap, lag=0.006); b.bound(ik, p.home, A_PLAN, V_BALANCE); b.warm()
    t = 0.0; ts, qs, dts = [], [], []
    pos, vel, pull, drag, lies, holds, seen, ok = rng.uniform(-90,90,2), np.zeros(2), np.zeros(2), 100.0, False, True, 0.0, True
    stalls = seed % 3 == 2
    for i in range(2500):
        dt = float(rng.choice([1/800, 1/200, 0.0051, 0.0075], p=[.1,.7,.1,.1]))
        if stalls and rng.random() < 0.01: dt = float(rng.choice([0.0, 1e-7, 0.05, 0.3, 1.0]))
        t += dt
        if rng.random() < 0.03:
            pos = rng.uniform(-120,120,2)*rng.choice([0,0.05,0.3,1.0]); vel = rng.normal(0,1,2)*rng.choice([0,3,40,800]); 
            pull = rng.normal(0,1,2)*rng.choice([0,60,400,3000]); drag=float(rng.choice([0,30,120,600,1000])); 
            lies = bool(rng.random()<0.5); holds=bool(rng.random()<0.6); ok = bool(rng.random()<0.92)
        if rng.random()<0.005: b.set_target(rng.uniform(-90,90,2)*rng.choice([0,0.1,1]))
        if rng.random()<0.002: b.throw(rng.uniform(-60,60,2), rng.normal(0,300,2))
        if rng.random() < 0.6: seen = t - rng.choice([0,0.02,0.05,0.2])
        v = np.zeros(2) if lies else vel
        pos = pos + v*dt
        est = dict(ok=True,pos=pos.copy(),vel=v.copy(),lies=lies,pull=pull.copy(),drag=drag,holds=holds,bias=pull-drag*v/math.hypot(v[0],v[1],8.0),level=pull*0.3,seen=seen) if ok else dict(ok=False, level=pull*0.3)
        pose = b(t, est)
        assert np.isfinite(pose).all()
        worst["a"] = max(worst["a"], math.hypot(*b.a)/b.a_cap)
        key = (ok, lies, holds, b.way is not None, b.push > 0); branches[key] = branches.get(key,0)+1
        ts.append(t); qs.append(ik.reach(p.home+pose)[0]); dts.append(dt)
    ts, qs, dts = map(np.array, (ts, qs, dts))
    good = np.diff(ts) > 1e-4
    sp = np.abs(np.diff(qs,axis=0)).max(1)[good]/np.diff(ts)[good]
    worst["v"] = max(worst["v"], sp.max())
    if not stalls: worst["acc"] = max(worst["acc"], float(guard_readings(ts,qs)[1].max()))
    else:
        keep = np.concatenate([[True], good]); worst["stall"] = max(worst["stall"], float(guard_readings(ts[keep],qs[keep])[1].max()))
print(ball, "cap", p.tilt_cap, "worst |a|/cap %.6f  crank speed %.2f of %.2f deg/s  accel %.0f of %.0f, with stalls %.0f" % (worst["a"], worst["v"], V_BALANCE, worst["acc"], A_PLAN, worst["stall"]))
print("branches (ok,lies,holds,way,push):", {k:v for k,v in sorted(branches.items())}, "%.0f s"%(time.time()-T0))
