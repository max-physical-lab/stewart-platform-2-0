import sys, numpy as np, tests.test_kfkernel as T
from control.estimator import BallKF, KFSpec
eps=np.finfo(float).eps
def run(seed,spec):
    rng=np.random.default_rng(seed); new,ref=BallKF(.4,spec),T._Ref(.4,spec); t=0; fr=[]; rel=absx=0
    for i in range(1200):
        t+=1.25e-3; a=rng.normal(size=2)*300
        for k in (new,ref): k.predict(t,a)
        if i%7==0: fr.append((t-rng.choice([0,3e-4,1.25e-3]),rng.normal(size=2)*40))
        while fr and fr[0][0]<=t-.02:
            m=fr.pop(0)
            for k in (new,ref): k.correct(*m)
        if new.x is not None:
            d=np.abs(new.x-ref.x).max(); absx=max(absx,d); rel=max(rel,d/eps/np.abs(ref.x).max())
            assert [h[0] for h in new.hist]==[h[0] for h in ref.hist]
    return np.abs(new.x-ref.x).max()/eps/np.abs(ref.x).max(), rel, absx
for bm in (600.,50.,1e12):
  for ad in (0.,.02):
    r=np.array([run(s,KFSpec(bias_max=bm,adapt=ad)) for s in range(30)])
    print("bias_max",bm,"adapt",ad,"end ulp med/max",np.median(r[:,0]).round(1),r[:,0].max().round(1),"any tick ulp max",r[:,1].max().round(0),"abs max",r[:,2].max(),flush=True)
