import sys,math,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from multiprocessing import Pool
from hw.ballsample import resolve
def go(a):
    eng,ballname,deg,ctl,half=a
    b=resolve(ballname); law=J.law_of(b.k,ctl); cone=J.TiltCone(J.HOME,J.PIVOT,J.CAP)
    u=np.array([math.cos(math.radians(deg)),math.sin(math.radians(deg))])
    # the law's own shaper, saturated: want +-cap along u, turned about every `half` s
    law._want=lambda t,est: u*law.a_cap*(1 if int(t/half)%2==0 else -1)
    e=J.Engine(eng,J.HOME); t=e.t; asked=[];got=[];tt=[]; op=8; last=J.HOME; nxt=t; sp_=0;qp=None;age=0;read=0
    while t<4*half+.3:
        o1=0
        if t>=nxt: last=cone.place(J.HOME+law(t,{"ok":True,"pos":np.zeros(2),"vel":np.zeros(2),"bias":np.zeros(2)})); o1=1|op; op=0; nxt+=.0085
        p,s,o=e.step(o1,last,J.DT); t+=J.DT; asked.append(last[3:5].copy());got.append(p[3:5]);tt.append(t); age=max(age,0 if math.isnan(o["age"]) else o["age"]); read=max(read,o["read"])
        if qp is not None: sp_=max(sp_,np.degrees(np.abs(s-qp)).max()/J.DT)
        qp=s
    e.close(); A,G=np.array(asked),np.array(got)
    rate=np.abs(np.gradient(np.convolve(A@[u[1],u[0]] ,np.ones(8)/8,"valid"),J.DT)).max()
    err=np.hypot(*(A-G).T); lag=min(range(120),key=lambda n:np.abs(A[:len(A)-n]-G[n:]).mean())*1.25
    return a,round(lag,1),round(float(err.max()),2),round(float(sp_),1),round(age*1e3,1),round(read),o["exits"],o["trips"]
jobs=[(e,b,d,None,h) for e in ("tip","base") for b in ("tennis",) for d in range(0,180,15) for h in (.35,)]
jobs+=[("tip",b,d,None,.35) for b in ("golf","pingpong") for d in (0,45,90,135)]
jobs+=[("tip","tennis",d,{"share":s},.35) for s in (.1,.3) for d in (0,45,90)]
if __name__=="__main__":
    print("engine ball azimuth ctl | best-fit lag ms, max tilt err deg, crank deg/s, age ms, read, exits, trips")
    with Pool(4) as p:
        for r in p.imap(go,jobs): print(r)
