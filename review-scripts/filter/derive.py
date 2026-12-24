import math, numpy as np
from hw.ball import BALLS
from hw.ballsample import sample_ball
from control.balancer import gains, ControlSpec
from control.estimator import BallKF, KFSpec
from core.units import G_MM
print("ball: kinetic, static resistance, g sin/(1+k) for 1.8, 3.5 deg  (mm/s2)")
for n,b in BALLS.items():
    g=G_MM/(1+b.k); print(n, round(g*b.roll/b.radius), round(g*b.breakaway/b.radius), round(g*math.sin(math.radians(1.8))), round(g*math.sin(math.radians(3.5))))
B=[sample_ball(s) for s in range(4000)]
for host in ("tennis",):
    kin=np.array([G_MM/(1+b.k)*b.roll/b.radius for b in B]); st=np.array([G_MM/(1+b.k)*b.breakaway/b.radius for b in B]); g=np.array([G_MM/(1+b.k) for b in B])
    print("sampled kinetic max/p90", kin.max(), np.percentile(kin,90), "static max/p90/p50", st.max(), np.percentile(st,90), np.median(st))
    for lean in (0,1.3,1.8,3.5): 
        L=g*math.sin(math.radians(lean)); print("lean",lean,"kin+lean>600: %.3f  static+lean>600: %.3f"%((kin+L>600).mean(),(st+L>600).mean()), "max", round((kin+L).max()), round((st+L).max()))
K=gains(ControlSpec(),18.6); print("K",K, "offset mm per mm/s2 past the bound (no at_rest)",(1+K[2]+K[3])/K[0])
# filter steady gains @60 and 100 fps, and an excess constant force f
for fps in (60,100,120):
    kf=BallKF(.55); n=round(800/fps); T=n/800
    kf.x=np.zeros((2,3)); kf.P=np.diag([.25,250000.,90000.])
    for i in range(400):
        for _ in range(n): x,P=kf._step(kf.x,kf.P,np.zeros(2),1/800); kf.x,kf.P=x,P
        G=P[:,0]/(P[0,0]+.25); kf.P=P-np.outer(G,P[0])
    A=np.array([[1,T],[0,1]]); M=(np.eye(2)-np.outer(G[:2],[1,0]))@A
    # truth error e+ = M e + (I-KH) f [T^2/2,T]
    d=(np.eye(2)-np.outer(G[:2],[1,0]))@np.array([T*T/2,T]); ss=np.linalg.solve(np.eye(2)-M,d)
    print(fps,"gain",G.round(3),"eig",np.abs(np.linalg.eigvals(M)).round(3),"sd p,v,b",np.sqrt(np.diag(kf.P)).round(2),"est error per 100 mm/s2 past bound: pos %.2f mm vel %.1f mm/s"%(100*ss[0],100*ss[1]))
