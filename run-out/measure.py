"""Paired public synthetic benchmark. Run from the candidate commit."""
import csv
import itertools
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import cv2
import numpy as np
from vision import synth, detect
from vision.cli import ball_gate
from vision.score import is_hit
from vision.validate import Case, camera, scene, OUTLIER_PX

cv2.setNumThreads(1)
tmp=tempfile.TemporaryDirectory()
before=Path(tmp.name)/"prior_ball"
before.mkdir()
(before/"__init__.py").touch()
for fn in ("detect.py","ellipse.py"):
    (before/fn).write_bytes(subprocess.check_output(["git","show","9b5b90216:vision/"+fn]))
sys.path.insert(0,tmp.name)
from prior_ball import detect as old

cam=camera()
rng=np.random.default_rng(20492026)
out=Path(os.environ["OUT"])
mods={"base":old,"sphere":detect,"no_round":detect}
def detectors(r):
    spec=ball_gate(cam,r)
    return {label:mod.Detector(mod.DetectorSpec(**spec,max_round=1e6 if label=="no_round" else 1.2),cam.f,(cam.cx,cam.cy)) for label,mod in mods.items()}
def image(pixels,im):
    g=cv2.GaussianBlur(pixels.astype(np.float32),(0,0),im.blur_px)
    noise=rng.standard_normal(g.shape,dtype=np.float32)
    g+=noise*np.sqrt(im.read_noise**2+im.shot_gain*g)
    return np.clip(np.rint(g),0,255).astype(np.uint8)
def pictures():
    for r,pol,xy in itertools.product([17.5,21.34,33.5],["bright","dark"],[(86.4,-18.7),(-38.3,68.6)]):
        im=synth.Imaging(polarity=pol,seed=int(r*17),blur_px=0)
        R,x,c=scene(cam,Case(xy,r))
        p,d=synth.truth(cam,R,c,r)
        a=synth.render(cam,R,x,c,r,im)
        im=synth.Imaging(polarity=pol)
        ctr=np.array([cam.cx,cam.cy])
        at=p+(p-ctr)*(d/(2*cam.f))**2
        ds=detectors(r)
        for direction,edge,h in itertools.product(range(8),["line","curve"],range(0,61,10)):
            t=direction*np.pi/4
            normal=np.array([np.cos(t),np.sin(t)])
            limb=d/2*np.sqrt(1+((at-ctr)@normal)**2/(cam.f**2+d*d/4))
            v=at+(1-h/50)*limb*normal
            b=a.copy()
            if h:
                color=int(rng.integers(3,17))
                if edge=="line":
                    u=np.array([-normal[1],normal[0]])*limb*1.85
                    w=normal*2.4*limb
                    cv2.fillConvexPoly(b,np.rint([v-u,v+u,v+u+w,v-u+w]).astype(np.int32),color)
                else:
                    rad=round(2.1*limb)
                    cv2.circle(b,tuple(np.rint(v+rad*normal).astype(int)),rad,color,-1)
            yield image(b,im),p,d,ds,("ball",h,r,pol,edge,direction,xy[0])
def empty():
    ds=detectors(20.)
    R,x=synth.level_plate(cam)
    for kind,i in itertools.product(["sticker","board","lamp","ring","holes","spots","empty","open"],range(32)):
        im=synth.Imaging(markers=kind=="sticker",glare=kind=="lamp",seed=i%6,blur_px=0)
        b=synth.render(cam,R,x,np.empty((0,3)),20.,im)
        u,v=map(int,rng.integers([370,250],[940,710]))
        rad=int(rng.integers(57,126))
        if kind=="sticker":
            for n in range(6):
                x0,y0=100+185*n,330+int(rng.integers(-150,150))
                b[y0:y0+80,x0:x0+80]=173
                b[y0+10:y0+70,x0+10:x0+70]=cv2.aruco.generateImageMarker(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_250),168+n,60)
        if kind=="board":
            size=int(rng.integers(640,878))
            board=cv2.aruco.CharucoBoard((18,18),15,9.75,cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_250))
            b[30:30+size,200:200+size]=board.generateImage((size,size))
        if kind=="lamp":
            cv2.line(b,(u-210,v-145),(u+206,v+145),251,int(rng.integers(6,19)))
        if kind=="open":
            cv2.ellipse(b,(u,v),(rad,rad),float(rng.uniform(0,360)),-90,90,int(rng.integers(95,222)),-1)
        if kind=="ring":
            cv2.circle(b,(u,v),rad,199,int(rng.integers(3,13)))
        if kind in ("holes","spots"):
            cv2.rectangle(b,(u-149,v-143),(u+122,v+130),10,-1)
            for dx,dy in ((-81,-80),(-77,71),(0,0),(72,60),(68,-69)):
                cv2.circle(b,(u+dx,v+dy),int(rng.integers(14,29)),224 if kind=="spots" else 87,-1)
        yield image(b,synth.Imaging()),np.array([u+.5,v+.5]),2.*rad,ds,(kind,-1,20,"none","none",i,0)
def percentile(v,p):
    return round(float(np.percentile(v,p)),3) if len(v) else "-"
def quantile(v):
    return [percentile(v,50),percentile(v,95)]
def report(rows):
    for label,mode in itertools.product(mods,["A","T"]):
        these=[r for r in rows if r["method"]==label and r["pass"]==mode]
        def group(name,rs):
            hits=[r for r in rs if r["hit"]]
            print(label,mode,name,len(rs),"found",len(hits),"wrong",sum(r["wrong"] for r in rs),"reacq",sum(r["back"] for r in rs),"err",quantile([r["err"] for r in hits]),"confidence",percentile([r["conf"] for r in hits],50),"ms",*[percentile([r["ms"] for r in rs],p) for p in (50,99)])
        for h in range(0,61,10):
            group(h,[r for r in these if r["hide"]==h])
        group("balls",[r for r in these if r["kind"]=="ball"])
        group("decoys",[r for r in these if r["kind"]!="ball"])
        print("false",[(k,sum(r["wrong"] for r in these if r["kind"]==k)) for k in sorted(set(r["kind"] for r in these))])
rows=[]
print("opencv",cv2.__version__,"numpy",np.__version__,flush=True)
for i,(img,p,d,ds,tag) in enumerate(itertools.chain(pictures(),empty())):
    prior=(p[0]+1.4,p[1]-1.4,d*1.03)
    if i==0:
        for dt in ds.values():
            for _ in range(10):
                dt.detect(img)
                dt.detect(img,prior)
    for mode,guess in (("A",None),("T",prior)):
        for name in (["base","sphere","no_round"] if i%2 else ["sphere","base","no_round"]):
            dt=ds[name]
            start=time.perf_counter_ns()
            got=dt.detect(img,guess)
            ms=(time.perf_counter_ns()-start)/1e6
            err=float(np.linalg.norm(got.px-p)) if got else None
            back=bool(got and mode=="T" and got.mode!="track")
            right=bool(got and tag[0]=="ball" and is_hit(err,OUTLIER_PX,got.d_px/d))
            row=dict(zip(["kind","hide","mm","shade","shape","dir","pos"],tag))
            row.update({"method":name,"pass":mode,"hit":right and not back,"wrong":bool(got and not right),"back":back,"err":err,"conf":got.conf if got else None,"ms":ms})
            rows.append(row)
with open(out/"samples.csv","w") as stream:
    writer=csv.DictWriter(stream,rows[0])
    writer.writeheader()
    writer.writerows(rows)
report(rows)
