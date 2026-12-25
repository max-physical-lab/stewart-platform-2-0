import sys, numpy as np, time
from loop import *
t0 = time.time()
for ball in ("tennis0", "tennis3", "golf", "pingpong", "rand1", "rand5"):
    r = Run(ball, seed=1, at=(60.0, 20.0)).run(8.0); r.law.set_target([-50, 0]); r.run(4.0); q = r.a(); 
    s = q[q[:,0] > 4]; s = s[s[:,0] < 8]; e = q[q[:,0] > 10]
    print(NEW, f"{ball:9s} rails {r.rails} at 4-8 s off {np.hypot(s[:,1],s[:,2]).max():.1f} mm sway {np.degrees(np.sqrt(((s[:,5:7]-s[:,5:7].mean(0))**2).sum(1).mean())*1.55/9806.65):.2f} deg; after the move {np.hypot(e[:,1]+50,e[:,2]).max():.1f} mm, max est err {np.nanmax(np.hypot(q[400:,9]-q[400:,1],q[400:,10]-q[400:,2])):.1f}")
print(time.time() - t0)
