"""LAB, step 2's number: the C by which cone-bound's gains must be raised so that J.a + v'Hv <= A_G at the start of a straight stop from V, over its test's own cones (region.rs a_straight_stop_...)."""
import sys; sys.path.insert(0,'lab')
import numpy as np
from tilt import IK,HOME,PIV
from kin.crank import pose_rotation
A_G=4398.; e=2e-2
def q(rp,piv):
    P=np.empty((len(rp),6))
    for k,(r,p) in enumerate(rp): M=pose_rotation(r,p,0.); P[k]=np.r_[HOME[:3]+piv-M@piv,r,p,0]
    o,ok=IK.reach_many(P); assert ok.all(); return np.degrees(o)
def need(piv,cap,Vs):
    lim=lambda r: r*np.c_[np.cos(T),np.sin(T)]
    T=np.linspace(0,2*np.pi,24,endpoint=False); X=np.concatenate([lim(cap*k/8) for k in range(9)])
    f=lambda d:q(X+d,piv); q0=f(np.zeros(2)); ex,ey=np.array([e,0.]),np.array([0.,e])
    px,mx,py,my=f(ex),f(-ex),f(ey),f(-ey); J=np.stack([(px-mx),(py-my)],-1)/2/e
    Hxx,Hyy=(px-2*q0+mx)/e**2,(py-2*q0+my)/e**2; Hxy=(f(ex+ey)-f(ex-ey)-f(ey-ex)+f(-ex-ey))/4/e**2
    ring=lim(cap); g=np.abs(np.concatenate([J[:24],J[-24:]])).max((0,1)); out=[]
    for V in Vs:
        C=0; share=0
        for t in np.linspace(0,2*np.pi,72,endpoint=False):
            d=np.array([np.cos(t),np.sin(t)]); full=(np.abs(J)@np.abs(d)).max(1); v=V/full
            Q=np.abs(Hxx*d[0]**2+2*Hxy*d[0]*d[1]+Hyy*d[1]**2)*(v[:,None]**2)/A_G      # of the budget, per leg
            R=np.abs(J@d)/(g@np.abs(d)); C=max(C,(R/(1-Q)).max()); share=max(share,Q.max())
        out.append((V,round(C,3),round(share,3)))
    return out
for piv,cap in [(0,21.2),(-20,21.2),(20,21.2),(0,12.),(0,8.),(15,24.)]:
    print(piv,cap,'(V deg/s, C needed, largest curvature share of the budget)',need(PIV+np.array([0,0,piv]),cap,(74.3,100.,125.,150.)))
