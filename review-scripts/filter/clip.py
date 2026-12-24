# The filter alone, 60 fps, a true constant unmodelled force `f` for 10 s (then gone), frames 20 ms late; a 0.4 s gap at 5 s; the errors
import numpy as np
from control.estimator import BallKF, KFSpec
def go(f, spec, gap, lat=.02, fps=60., jump=None):
    kf=BallKF(.55,spec); rng=np.random.default_rng(1); p=v=0.; q=[]; nxt=0.; E=[]
    for i in range(int(12*800)):
        t=i/800; kf.predict(t,np.zeros(2)); F=f if t<10 else 0.
        if t>=nxt-1e-9:
            nxt+=1/fps
            if not (gap and 5<=t<5+gap): q.append((t,np.array([p,0.])+rng.normal(0,.2,2)))
        while q and q[0][0]+lat<=t: kf.correct(*q.pop(0))
        # a hand that keeps the ball near: v is bounded by a wall-less model: use the frame of the falling ball
        if kf.x is not None: E.append((t,kf.x[0,0]-p,kf.x[0,1]-v,kf.x[0,2]-F,kf.P[2,2]**.5,np.linalg.eigvalsh(kf.P).min()))
        p+=v/800+F/800**2/2; v+=F/800
    E=np.array(E); w=lambda a,b:E[(E[:,0]>=a)&(E[:,0]<b)]
    s=w(3,4.9); g=w(5,5+(gap or .1)+.02); a=w(5.8,9.9); r=w(10,11); after=np.flatnonzero(np.abs(r[:,2])>20); 
    return f"f {f:5.0f} | steady rms p {np.sqrt((s[:,1]**2).mean()):6.2f} v {np.sqrt((s[:,2]**2).mean()):6.1f} b {np.abs(s[:,3]).mean():6.0f} | gap max p {abs(g[:,1]).max():6.1f} v {abs(g[:,2]).max():6.0f} | after gap rms p {np.sqrt((a[:,1]**2).mean()):5.2f} v {np.sqrt((a[:,2]**2).mean()):5.1f} | force gone: v err max {abs(r[:,2]).max():5.0f}, <20 after {r[after[-1],0]-10 if len(after) else 0:.2f} s | sd b {a[:,4].mean():.0f} P min eig {E[:,5].min():.1e}"
for f in (400,600,900,1900):
    for n,s in (("old",KFSpec(bias_max=1e9)),("new",KFSpec())): print(n,go(f,s,.4))
