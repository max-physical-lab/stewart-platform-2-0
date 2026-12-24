import sys,json,numpy as np; S=sys.argv[1]; sys.path.insert(0,S)
import joint as J
from host.rules.dynamics import model_for
from core.rig import rig_of
from hw.motor_dq import kt_bench,R,I_MAX,torque
from hw.servo import load
from plant.plant import ASSETS
dyn=model_for(rig_of()); _,fixed=load(ASSETS/"servo.json"); kt=kt_bench(fixed); N,eta=dyn.drive["ratio"],dyn.drive["efficiency"]
print("ratio",N,"eta",eta,"crank inertia",dyn.drive["inertia"],"kt",kt)
for v,test in (("tip","F6"),("main","F6"),("tip","H6"),("main","H6"),("tip","G6")):
    o,tr=J.run(v,test,seed=3,secs=9,trace=True)
    q=tr[:,11:17]; t=tr[:,0]; ok=~np.isnan(q).any(1); q,t,p=q[ok],t[ok],tr[ok,1:7]
    qd=np.gradient(q,t,axis=0); qdd=np.gradient(qd,t,axis=0)
    # 3-tick mean: the drive cannot follow a single tick
    qdd=np.apply_along_axis(lambda c:np.convolve(c,np.ones(4)/4,"same"),0,qdd)
    worst=np.argsort(-np.abs(qdd).max(1))[:150]; idx=np.unique(np.r_[worst,np.arange(0,len(t),12)]); I=[];P=[];tau=[]
    for i in idx:
        m=dyn.model(p[i],qd[i]); tc=m["M"]@qdd[i]+m["h"]+m["g"]
        im=tc/(N*eta)/kt; I.append(im); w=qd[i]*N; P.append(tc/eta*qd[i]+1.5*0+2*0+im**2*R)
    I,P=np.array(I),np.array(P); el=np.clip(P,0,None)
    print(f"{v:5}{test} per motor A: peak {np.abs(I).max():.2f} (limit {I_MAX}); bus0 sum|I| {np.abs(I[:,:3]).sum(1).max():.2f} bus1 {np.abs(I[:,3:]).sum(1).max():.2f} all six {np.abs(I).sum(1).max():.2f}; supply W bus0 {el[:,:3].sum(1).max():.1f} bus1 {el[:,3:].sum(1).max():.1f} all {el.sum(1).max():.1f} -> A at 24 V {el.sum(1).max()/24:.2f}; regen W {np.clip(-P,0,None).sum(1).max():.1f}; motor rpm {np.abs(qd).max()*N*9.549:.0f}; qdd peak {np.degrees(np.abs(qdd).max()):.0f}; rms A {np.sqrt((I**2).mean()):.2f}")
