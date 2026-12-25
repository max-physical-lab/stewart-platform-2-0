"""A ball that comes over the centre at 1.8 of the speed, is braked by the plate and is let go of as it stops (the author's own run pg-a1t0, seed 3, push 3):
the judge credits the speed of before the let-go and passes the run."""
import math
import numpy as np
from control.balltests import program
from control.pointplan import throw
from host.base.balljudge import judge, said

p = program("H1", 1)
t = np.arange(0.0, p.secs, 1 / 120)
xy, pushed = np.zeros((len(t), 2)), []
for (at, x, y), (when, vx, vy) in zip(p.targets, p.pushes):
    speed = math.hypot(vx, vy); u = np.array([vx, vy]) / speed
    far, on = math.hypot(x, y), t >= at
    xy[on] = [x, y]
    go = when + 0.1
    s, v, law, prev = -far, 0.0, throw((x, y), (0.0, 0.0), (vx, vy), 1800.0), None
    for i in np.where(t >= go)[0]:
        # (rolls up at 90 mm/s; 4 mm before the centre the plate brakes it at 700 mm/s2; it stops and lies there)
        v = min(v + 300 / 120, 90.0) if s < -4.0 else max(v - 700 / 120, 0.0)
        s += v / 120
        xy[i] = u * s
        if prev is None and law.lead(xy[i], u * v, t[i] - go): prev = t[i]; gave = v
    if prev is None: print("not let go"); continue
    pushed.append((prev, vx, vy)); print(f"let go of at {prev:.2f} s, {gave:.0f} mm/s, {float(xy[np.searchsorted(t, prev)] @ u):.1f} mm past; the ball then rolls {float((xy[min(len(t)-1, np.searchsorted(t, prev + 1.0))] - xy[np.searchsorted(t, prev)]) @ u):.1f} mm on")
v = judge(p, np.column_stack([t, xy]), p.secs, pushed=pushed)
print(said(v), v["pushes"])
