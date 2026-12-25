import sys; import cases as c
from loop import *
def show(q, t0, t1, n=24):
    m = np.where((q[:,0] >= t0) & (q[:,0] < t1))[0]
    for k in m[:: max(1, len(m)//n)]: print("  t %.3f x %7.2f y %6.2f v %6.1f %6.1f est %7.2f %6.2f v %6.1f %6.1f lies %1.0f push %4.0f pull %5.0f %5.0f drag %4.0f a %5.0f %5.0f" % tuple(q[k,[0,1,2,3,4,9,10,11,12,13,14,15,16,17,5,6]]))
if __name__ != "__main__": raise SystemExit
print("hand20, tennis")
w = max(range(8), key=lambda i: c.hand20(f"tennis{i}", i)[1])
r = Run(f"tennis{w}", w, at=(20.0, 0.0)); r.held = lambda t: t < 3.0; r.run(4.0); show(r.a(), 0.0, 3.0, 8); show(r.a(), 2.98, 3.7, 26)
print("loss1, golf"); r = Run("golf", 8, at=(60.0, 0.0)); r.blind = lambda t: 0.6 <= t < 1.6; r.run(3.0); show(r.a(), 0.55, 2.2, 26)
print("lean4 rand"); w = max(range(14), key=lambda i: c.lean4(f"rand{i}", 10+i)[1]); print(w, BALLS[f"rand{w}"][:2], BALLS[f"rand{w}"][2][:6] * np.array([1,1,G/1.5,G/1.5,1,1]))
r = Run(f"rand{w}", 10+w, at=(60.0, 0.0), lean=(G * math.sin(math.radians(4)) / 1.55, 0.0)).run(8.0); q = r.a(); k = np.argmax(np.hypot(q[:,1],q[:,2]) * (q[:,0] > 4)); print("worst at", q[k,0]); show(q, q[k,0]-1.2, q[k,0]+.3, 30)
