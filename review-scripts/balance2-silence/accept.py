import sys; sys.path.insert(0,"/home/user/stewart-platform-2-0")
import cv2,numpy as np,glob
from vision import synth
from vision.validate import Case,camera,scene
from vision.detect import Detector,DetectorSpec
cam=camera(); det=Detector(DetectorSpec(),cam.f,(cam.cx,cam.cy)); rng=np.random.default_rng(3)
fs=["tests/fixtures/stickers_bright.png","tests/fixtures/stickers_dim_ring.jpg"]+[f"docs/process/{x}" for x in ("111-camera-under-cover-in-ring.jpg","112-camera-top-view-through-plates.jpg","113-camera-eye-home.jpg","117-eyecam-live-z12.jpg","146-replay-camera-sees-ball.jpg","391-rally-ball-rising-to-wall.jpg")]
R,x,b=scene(cam,Case((0.,0.),400.)); ims={"synth ceiling+plate":synth.render(cam,R,x,np.array([[0,0,-1e5]])+0*np.asarray(b),32.0,synth.Imaging(),rng) if 0 else synth.render(cam,R,x,b,32.0,synth.Imaging(),rng)}
for f in fs:
    g=cv2.imread(f,0)
    if g is not None: ims[f.split("/")[-1]]=cv2.resize(g,(cam.w,cam.h))
for k,im in ims.items():
    im=np.clip(im+rng.normal(0,1.5,im.shape),0,255).astype(np.uint8); hit=[];
    s=det.detect(im)
    for _ in range(150):
        d=float(rng.uniform(150,330)); p=rng.uniform((0,0),(cam.w,cam.h))
        r=det._refine(im,p[0],p[1],d,"track",det.spec.track_margin)
        if r is not None and r.conf>=det.spec.min_conf and (s is None or np.hypot(*(r.px-s.px))>40): hit.append(tuple(np.round(r.px).astype(int).tolist())+(round(r.d_px),round(r.conf,2)))
    print(f"{k:42} search: {None if s is None else (np.round(s.px).tolist(),round(s.d_px))}  track accepts another thing {len(hit)}/150 {hit[:3]}",flush=True)
