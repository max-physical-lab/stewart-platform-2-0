"""LAB. Where the crank's motion at rest comes from: the ball does not move, the camera's noise alone goes through filter, law and engine; each part of the estimate followed alone."""
import sys, math, numpy as np
sys.path.insert(0,'lab'); import tilt
from tilt import *
def part(law, est, W=135.):
    "a told by the shaper for the estimates est (n,3) of one axis at 120 Hz, linear: per channel (p, v, b, all) the crank deg/s rms, and its spectrum"
    h=1/LAW_HZ; w=law.omega; K0,K1,K2,K3=law.K; n=len(est); out={}
    for name,c in dict(p=(1,0,0),v=(0,1,0),b=(0,0,1),all=(1,1,1)).items():
        x1=a=0.; A=np.zeros(n)
        for i in range(n):
            p,v,b=est[i]*c; u=-b*(1+K2+K3)-K0*p-K1*v-K2*x1-K3*a
            x1+=w*h*(u-x1); a+=w*h*(x1-a); A[i]=a
        out[name]=A
    return out
def eng(A):
    "the engine's filter at 800 Hz, no caps: crank deg/s along one axis (1.0 deg of crank a deg of tilt)"
    x=v=0.; o=np.zeros(int(len(A)*HZ/LAW_HZ)-1); dt=1/HZ
    for i in range(len(o)):
        t=A[int(i*LAW_HZ/HZ)]; v+=(W_ENG*W_ENG*(t-x)-2*W_ENG*v)*dt; x+=v*dt; o[i]=v
    return o/D
if __name__=='__main__':
    for sig in (.2,):
        for l in sys.argv[1].split(';'):
            law,new=made(l); est=new(); rng=np.random.default_rng(1); E=[]; a_exp=np.zeros(2); cmd=np.zeros(2); cv=np.zeros(2); lat=.025; fr=[]
            for i in range(120*40):
                t=(i+1)/120.; est.predict(t,a_exp)
                a_exp=a_exp+(cmd-a_exp)*(1-math.exp(-(1/120.)/LAG)); fr.append((t-.004,rng.normal(0,sig,2)))
                while fr and fr[0][0]+lat<=t: q=fr.pop(0); est.correct(*q)
                st=est.state()
                if not st['ok']: continue
                E.append([st['pos'],st['vel'],st['bias']]); law(t,st)
                for _ in range(7): acc=W_ENG**2*(law.a-cmd)-2*W_ENG*cv; cv=cv+acc/840.; cmd=cmd+cv/840.
            E=np.array(E)[600:]; r=part(law,E[:,:,0]); g={k:eng(v)[800:] for k,v in r.items()}
            f=np.fft.rfftfreq(len(g['all']),1/HZ); S=np.abs(np.fft.rfft(g['all']))**2; c=np.cumsum(S)/S.sum()
            print(f"{l:12} noise {sig} mm | est sd p {E[:,0].std():.3f} mm v {E[:,1].std():.2f} mm/s b {E[:,2].std():.1f} mm/s2 | crank deg/s rms: "+' '.join(f"{k} {v.std():.2f}" for k,v in g.items())+' | power below Hz: 25%% %.1f 50%% %.1f 75%% %.1f 90%% %.1f'%tuple(f[np.searchsorted(c,x)] for x in (.25,.5,.75,.9)))
