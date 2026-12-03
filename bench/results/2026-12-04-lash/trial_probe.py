import sys, numpy as np
from dataclasses import replace
from evals import montecarlo as mc
from evals.scenarios import run
from evals.perturb import parse
from control.balancer import ControlSpec, overrides
i0=int(sys.argv[1]); pert=sys.argv[2]; ctl=sys.argv[3] if len(sys.argv)>3 else ""
rng=np.random.default_rng(5)
for i in range(i0+1):
    case,ball,cam=mc.draw(rng)
m,log=run(case,ball,camera=cam,seed=i0,perturb=parse(pert),control=replace(ControlSpec(),**overrides(ctl)))
t=log["t"]; last=t>t[-1]-1.5
pos=log["pos"][last]; est=log["est_pos"][last]; cmd=log["cmd"][last]
def f(x):
    x=x-x.mean(); F=np.abs(np.fft.rfft(x)); fr=np.fft.rfftfreq(len(x),np.median(np.diff(t[last]))); return fr[1:][F[1:].argmax()]
print(case["kind"],ball,"lost",m["lost"],"settle",m["settle"])
print("ball pos x amp",np.ptp(pos[:,0])/2,"y amp",np.ptp(pos[:,1])/2,"freq x %.2f y %.2f Hz"%(f(pos[:,0]),f(pos[:,1])))
print("est-vs-true rms mm",np.sqrt(np.mean((pos-est)**2)),"cmd roll/pitch amp",np.ptp(cmd[:,3])/2,np.ptp(cmd[:,4])/2,"cmd freq %.2f"%f(cmd[:,3]))
pose=log["pose"][last]
d=pose[:,3:5]-cmd[:,3:5]
print("pose-cmd tilt deg: mean",d.mean(0),"rms",np.sqrt((d**2).mean(0)),"lag-removed rms (std)",d.std(0))
print("est err vs pos err corr:", [float(np.corrcoef((est-pos)[:,k],d[:,1-k])[0,1]) for k in (0,1)])
print("cmd mean",cmd.mean(0).round(2),"pose mean",pose.mean(0).round(2)); print("ball mean",pos.mean(0).round(1),"est mean",est.mean(0).round(1))
d6=np.abs(log["pose"][:,:3]-log["cmd"][:,:3]).max(1)
print("t0",log["t0"]); big=np.where(d6>3)[0]; print("first |pose-cmd|>3mm at t=",t[big[0]] if len(big) else None, "n big",len(big),"of",len(t))
for k in (0,40,80,120,160,200,240,280,320): 
    if k<len(t): print(round(t[k],2),"cmd",log["cmd"][k].round(1),"pose",log["pose"][k].round(1))
A=np.degrees(log["joints"][:,:,0]); print("crank deg at t0 / end:",A[0].round(1),A[-1].round(1))
