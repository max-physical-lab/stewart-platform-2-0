"""The real detector behind the real sensor: a ball at rest, 120 fps, then a camera gap. argv: vision tree"""
import sys; sys.path.insert(0,sys.argv[1])
import resource; resource.setrlimit(resource.RLIMIT_AS,(6<<30,6<<30))
import numpy as np, time
from vision import synth
from vision.validate import Case,camera,scene
from vision.sensor import VisionSensor
from vision.source import Grab,Source
cam=camera()
class L(Source):
    virtual=True
    def __init__(s,g): s.g=list(g); s.t=0; s.info={}
    def now(s): return s.t
    def read(s,want=None):
        if not s.g: return None
        g=s.g.pop(0); s.t=g.t_recv; return g
def ims(n,seed,fall=0.):
    rng=np.random.default_rng(seed); out=[]
    for k in range(n):
        R,x,b=scene(cam,Case((10.,20.),20.0+fall*(n-k))); out.append(synth.render(cam,R,x,b,32.0,synth.Imaging(),rng))
    return out
def run(gap,last_dt,seed,fall):
    im=ims(6,seed,fall)+ims(4,seed+99); ts=[k/120 for k in range(5)]; ts.append(ts[-1]+last_dt); ts+= [ts[-1]+gap+k/120 for k in range(4)]
    s=VisionSensor(L([Grab(i,1+t,None,k) for k,(i,t) in enumerate(zip(im,ts))]),cam,autostart=False,queue_max=20)
    s.start(); s.ended.wait(60); return [f.px is not None for f in s.queue][6:],None if s.error is None else repr(s.error)[:110]
for gap in (0.3,1,5,60,200):
    for ld,fall in ((1/120,0),(1/120,8.),(1e-4,0),(2e-5,0)):
        r=[run(gap,ld,q,fall) for q in range(2)]
        print("gap",gap,"last spacing ms",round(1e3*ld,3),"falling mm/frame",fall,"dead",sum(e is not None for _,e in r),[t for t,_ in r],next((e for _,e in r if e),""),flush=True)
