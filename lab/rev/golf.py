import sys; from loop import *
for ball, n in (("golf", 0.3), ("golf", 0.45), ("pingpong", 0.45)):
    r = Run(ball, 8, at=(60.0, 0.0), noise=n).run(8.0); q = r.a(); m = q[:,0] > 3
    print(ball, n, "off max", np.hypot(q[m,1], q[m,2]).max().round(2), "lies share", q[m,13].mean().round(3), "drag est med/max", np.median(q[m,17]).round(1), q[m,17].max().round(1), "speed", np.hypot(q[m,3], q[m,4]).max().round(1))
    for k in range(600, 1600, 40): print("  t %.2f x %6.2f y %6.2f v %6.1f %6.1f est %6.2f %6.2f v %6.1f %6.1f lies %d push %4.0f pull %5.0f %5.0f drag %4.0f a %5.0f %5.0f" % tuple(q[k,[0,1,2,3,4,9,10,11,12,13,14,15,16,17,5,6]])) if n == .45 and ball == "golf" else None
