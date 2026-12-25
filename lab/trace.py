"""lab/trace.py LAW TEST SEED TRUTH FROM TO [STEP s]: the run along the line of its error"""
import sys
sys.path.insert(0, "lab")
import numpy as np, fast
law, test, seed, truth, a, b = sys.argv[1:7]
h = float(sys.argv[7]) if len(sys.argv) > 7 else 0.04
v, r, t0 = fast.fly(law, test, int(seed), truth, keep=True)
print(v["ok"], v.get("fail"), "t0", t0)
print("     t |   x      y   |  vx    vy  |   ax    ay  |  gx   gy | est x,y | est v | est b | held")
last = -9
for q in r:
    t = q[0] - t0
    if t < float(a) or t > float(b) or t - last < h - 1e-6: continue
    last = t
    print(f"{t:6.2f} | {q[1]:6.1f} {q[2]:6.1f} | {q[3]:5.0f} {q[4]:5.0f} | {q[5]:5.0f} {q[6]:5.0f} | {q[7]:4.0f} {q[8]:4.0f} | {q[9]:6.1f} {q[10]:6.1f} | {q[11]:5.0f} {q[12]:5.0f} | {q[13]:5.0f} {q[14]:5.0f} | {q[15]:.2f}")
