"""f9d.py WHAT SEEDS TESTS TRUTH: a path with one thing lifted, tennis. WHAT: as_is | rate (the bound of the tilt rate x1.4) | cap (the cone x1.4) | omega (the shaping pole x2, the bound stays) | truth (the law told the ball's place, speed and pull)"""
import sys,numpy as np,math,json; sys.path[:0]=[".","lab"]
import fast
from multiprocessing import get_context
import control.reference as R, dataclasses
SG=[]
class Smooth(R.Path):
    """a path as it is when smoothed over SIG s: twice the bell less the bell twice, so that a slow part of it stays where it is"""
    SIG=0.1; BELL=False
    def at(self,tau,kicked=True):
        s=self.SIG; k=np.arange(-10,11)*s/2; g=lambda q:np.exp(-k*k/2/q/q)/q; w=g(s) if self.BELL else 2*g(s)-g(s*2**.5); w=w/w.sum()
        return tuple(np.einsum('k,...kj->...j',w,x) for x in R.Path.at(self,np.add.outer(tau,k),kicked))
def uses(law,p):
    dt=.004; t=np.arange(0,p.duration,dt); a=p.at(t)[2]; w=np.gradient(a,dt,axis=0); m=np.hypot(*a.T)
    return float(np.max(np.hypot(*w.T)[3:-3]/np.array([law.rate_at(x,0.) for x in m[3:-3]])))
def fitted(law,path,most):
    """the path itself where it asks no more than `most` of the tilt rate; else smoothed as little as that takes"""
    if uses(law,path)<=most: return path,0.
    mk=lambda s:(setattr(Smooth,"SIG",s),Smooth(**{f.name:getattr(path,f.name) for f in dataclasses.fields(path)}))[1]
    lo,hi=0.,.5
    while hi-lo>.01:
        mid=(lo+hi)/2; lo,hi=(lo,mid) if uses(law,mk(mid))<=most else (mid,hi)
    return mk(hi),hi
def one(a):
    what,seed,test,truth=a; mk=fast.make_law
    def make(name):
        law,kf=mk(name); sh=law.shape
        def shape(om,w): sh(om*(2 if what=="omega" else 1),w)
        law.shape=shape
        if what.startswith("rate"):
            r=law.rate_at; f=float(what[4:]); law.rate_at=lambda *q:f*r(*q)
        if what[0] in "ub":
            Smooth.BELL=what[0]=="b"
            sp=law.set_path
            def set_path(path,t0):
                r=law.rate_at; q,s=fitted(law,path,float(what[1:])/100); sp(q,t0); SG.append(s)
            law.set_path=set_path
        if what.startswith("s"):
            sp=law.set_path
            def set_path(path,t0):
                Smooth.SIG=float(what[1:])/1e3; sp(Smooth(**{f.name:getattr(path,f.name) for f in dataclasses.fields(path)}),t0)
            law.set_path=set_path
        return law,kf
    fast.make_law=make
    if what=="cap":
        import control.balancer as B
        g=B.Balancer.__init__
        def init(self,k,c,cone,*x,**y): g(self,k,c,cone*1.4,*x,**y)
        B.Balancer.__init__=init
    v=fast.fly("pv,b,k|main" if what=="truth" else "main",test,seed,truth); fast.make_law=mk
    if what=="cap": B.Balancer.__init__=g
    return seed,bool(v["ok"]),v["path"]["max_mm"],v["path"]["at_s"],v["rail"]["contacts"],v["rail"]["first_s"],v["path"]["rms_mm"]
if __name__=="__main__":
    lo,hi=map(int,sys.argv[2].split("-")); n=hi-lo
    with get_context("spawn").Pool(4) as p:
        for q in sys.argv[3].split(","):
          for w in sys.argv[1].split(","):
            import json; R=p.map(one,[(w,s,q,sys.argv[4]) for s in range(lo,hi)]); open(sys.argv[5],'a').write(''.join(json.dumps([q,sys.argv[4],w,*map(float,r[:4]),float(r[4]),r[5],float(r[6])])+chr(10) for r in R)) if len(sys.argv)>5 else 0; print(f"{q} {sys.argv[4]} seeds {lo}-{hi-1} {w:8} passed {sum(r[1] for r in R)}/{n} rail {sum(r[4]>0 for r in R)} largest off med {np.median([r[2] for r in R]):.0f} p90 {np.percentile([r[2] for r in R],90):.0f} rms med {np.median([r[6] for r in R]):.1f}; rail at",[(r[0],r[5]) for r in R if r[4]],flush=True)
