"""Paths that pass the check, many past the law's own rate, followed by the hub's own bound law on an ideal plate with a rail: does the law keep the
tilt in the cone, its rate in rate_at, the crank within A_PLAN and v_max, on regular and on jittered ticks, the ball seen, lost and noisy?"""
import sys, math, random, numpy as np; sys.path[:0]=['.',sys.argv[2]]
from concurrent.futures import ProcessPoolExecutor
from fuzz import make
from evals.pathlimits import Bench
from control.balancer import ControlSpec
from control.balltests import program
from control.reference import Infeasible, asks, path
from host.safety.accel import A_PLAN, guard_readings
B=None
def job(x):
    global B
    B=B or Bench('tennis',ControlSpec())
    cls,s=x; rng=random.Random(f'L{cls}{s}'); law=B.law; law.reset()
    for _ in range(3000):
        if cls[0]=='F': p=program(cls,s).path
        elif cls=='fast': p=path(rng.choice(['circle','figure8','irregular']),rng.uniform(20,100),10**rng.uniform(-.3,.5),rng.uniform(.5,3),9.,rng.randrange(99))
        else: p=make(rng,cls)
        try: law.check_path(p,100.); break
        except Infeasible: pass
    else: return x,None
    jit=s%2
    law.set_path(p,0.); t=0.; q=np.zeros(2); v=np.zeros(2); T=[];A=[];P=[]; lost=0; rate=0.
    end=min(p.duration,9.)+.5
    while t<end:
        if rng.random()<.0005: lost=t+rng.uniform(.05,.6)
        est={'ok':t>=lost,'pos':q+np.array([rng.gauss(0,.3),rng.gauss(0,.3)]),'vel':v+np.array([rng.gauss(0,5),rng.gauss(0,5)]),'bias':np.array([60.,-30.])}
        r=law.rate_at(math.hypot(*law.a),0.); P.append(law(t,est)); T.append(t); A.append(law.a); rate=max(rate,math.hypot(*law.w)/r)
        dt=.00125 if not jit else rng.choice([.00125]*8+[.004,.0012,.012,.03])
        v=v+law.a*dt; q=q+v*dt; n=math.hypot(*q)
        if n>112: q*=112/n; v=v-q*(v@q)/(q@q)*1.5
        t+=dt
    ang,ok=B.ik.reach_many(B.home+np.array(P)); assert ok.all()
    sp,ac=guard_readings(np.array(T),ang)
    return x,(asks(p)['jerk']/law.w_cap,max(math.hypot(*a) for a in A)/law.a_cap,rate,sp.max(),ac.max()/A_PLAN)
if __name__=='__main__':
    N=int(sys.argv[1]); J=[(c,s) for c in ('any','overlap','short','tinyramp','edge','fast','F12','F14','F15','F16','F17') for s in range(N)]
    out={}
    with ProcessPoolExecutor(4) as ex:
        for (c,s),v in ex.map(job,J,chunksize=2):
            if v: out.setdefault((c,s%2),[]).append(v)
    print('class jittered n | past old jerk bound | tilt/cone | rate/bound | crank deg/s | crank accel/A_PLAN')
    for k,r in out.items():
        a=np.array(r); print(*k,len(a),'|',int((a[:,0]>1).sum()),'|',*(f'{x:.4f} |' for x in a[:,1:].max(0)))
