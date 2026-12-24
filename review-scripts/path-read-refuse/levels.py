"""Every level, 200 seeds, every ball: does the hub's own law let it pass, and by how much; the check's most against a 40 µs grid."""
import sys, math, numpy as np; sys.path.insert(0,'.')
from evals.pathlimits import Bench
from control.balancer import ControlSpec
from control.balltests import program, REACH_MM, SECS
from control.reference import asks, Infeasible
from hw.ball import BALLS
import time
laws={}
for b in BALLS:
    try: laws[b]=Bench(b,ControlSpec()).law
    except Exception as e: print(b,'no law',e)
for b,l in laws.items(): print(b,'a_cap',round(l.a_cap),'w0',round(l.limits.rate[0]),'w_edge',round(l.w_cap),'omega',round(l.omega,1),'v_peak',round(l.limits.v_peak,1))
def fine(p,g=4e-5):
    m=[0,0]
    for c in np.array_split(np.arange(0,p.duration+g,g),40):
        r,_,a=p.at(c); m=[max(m[0],np.hypot(*r.T).max()),max(m[1],np.hypot(*a.T).max())]
    return m
for n in range(1,18):
    w=[0,0]; bad={}
    t0=time.time()
    for s in range(200):
        p=program(f'F{n}',s).path; k=asks(p); w=[max(w[0],k['reach']),max(w[1],k['accel'])]
    cost=(time.time()-t0)/200
    f=max((fine(program(f'F{n}',s).path) for s in range(3)),key=lambda x:x[1]); k=max(asks(program(f'F{n}',s).path)['accel'] for s in range(3))
    print(f'F{n} reach {w[0]:.3f} accel {w[1]:.0f} fine/check accel {f[1]/k:.6f} reach fine {f[0]:.4f} {cost*1e3:.0f} ms refused for', [b for b,l in laws.items() if w[1]>l.a_cap or round(w[0],2)>REACH_MM], flush=True)
