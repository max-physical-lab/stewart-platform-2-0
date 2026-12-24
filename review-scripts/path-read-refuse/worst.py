"""The most the check can miss: shortest handlings piled on one moment, and on the shortest ramp; each scaled so that the check reads just the cap."""
import sys,math,random,time,numpy as np; sys.path.insert(0,'.')
from control.reference import *
from control.reference import Change
CAP=2289.; best={}; t0=time.time(); seed=0
while time.time()-t0<40:
    rng=random.Random(seed); seed+=1
    n=rng.randint(1,5); ramp=rng.choice([.04,2.5]); at0=rng.uniform(0,.04) if ramp<1 else rng.uniform(3,3.002)
    pt=lambda: ((0,rng.uniform(-1,1),rng.uniform(-1,1)),)
    cs=[(at0+rng.uniform(-.01,.01)*rng.choice([0,1]),.04,pt()) for _ in range(n)]; first=pt()
    def mk(f): return Path(tuple((k,x*f,y*f) for k,x,y in first),2.5,ramp,5.,tuple(Change(max(a,0),o,tuple((k,x*f,y*f) for k,x,y in c),2.5) for a,o,c in cs))
    f=CAP/asks(mk(1.))['accel']; p=mk(f)
    t=np.linspace(0,.2,20001) if ramp<1 else np.linspace(2.9,3.1,20001)
    tr=np.hypot(*p.at(t)[2].T).max(); 
    e=np.hypot(*p.at(5-t)[2].T).max() if ramp<1 else 0
    k=(ramp,n); best[k]=max(best.get(k,(0,)),(max(tr,e)/CAP,seed-1))
for k in sorted(best): print('ramp',k[0],'changes',k[1],'true/check %.3f'%best[k][0])
print(seed,'paths')
