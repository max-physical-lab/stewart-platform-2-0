import os, sys
sys.path.insert(0, os.getcwd())
mode = sys.argv[1]
mut = sys.argv[2] if len(sys.argv) > 2 else ""
if mut == "slope":
    p = "control/kfkernel.py"; s = open(p).read()
    assert "    x[10:] = 0.0\n" in s; open(p, "w").write(s.replace("    x[10:] = 0.0\n", ""))
elif mut == "drag":
    p = "control/kfkernel.py"; s = open(p).read()
    assert "s.drag_sd * s.drag_sd" in s; open(p, "w").write(s.replace("s.drag_sd * s.drag_sd", "0.0 * s.drag_sd"))
elif mut == "runup":
    p = "control/balancer.py"; s = open(p).read()
    old = "        return way.left(tau)\n"
    assert old in s; open(p, "w").write(s.replace(old, "        at = way.at(tau)\n        return at[0], at[1], at[2]\n"))

import numpy as np

if mode == "slope":
    from tests.test_ballfilter import Ball, DRAG, uneven
    b = Ball(v=(80.0, 0.0), drag=DRAG, pull=uneven, seed=1)
    b.run(2.0)
    learned = b.kf.x[10:].copy()
    b.hold = 1e9
    for i in range(6):
        b.p = b.p + np.array([2.0 if i % 2 else -2.0, 0.0])
        b.run(0.5, lambda t: np.array([-1500.0, 300.0]))
    after_hand = b.kf.x[10:].copy()
    b.hold = 0.0
    errs = []
    b.run(1.5, lambda t: np.zeros(2), lambda s: errs.append(float(np.hypot(*(s["pull"] - uneven(b.p))))))
    print("slope learned", np.round(learned, 3), "after_hand", np.round(after_hand, 3), "pull_err_released_last200", round(float(np.mean(errs[-200:])), 2))
elif mode == "drag":
    from tests.test_ballfilter import Ball, DRAG
    b = Ball(v=(100.0, 0.0), drag=DRAG, seed=2)
    b.run(2.0)
    d0 = b.kf.state()["drag"]
    b.hold = 1e9
    for i in range(4):
        b.p = b.p + np.array([2.0 if i % 2 else -2.0, 0.0])
        b.run(0.5, lambda t: np.array([-1500.0, 0.0]))
    b.hold = 0.0; b.drag = 250.0
    for _ in range(3):
        b.v = np.array([100.0, 0.0])
        b.run(1.5)
    print("drag learned", round(d0, 1), "after hand and swap to 250:", round(b.kf.state()["drag"], 1))
elif mode == "runup":
    from control.balancer import Balancer
    from tests.estimates import ball_at
    law = Balancer(0.55, (0.0, 0.0, 60.0), 19.5)
    law.shape(18.5, 4700.0)
    law.throw((100.0, 0.0), (250.0, 0.0))
    law(0.0, ball_at((0.0, 0.0), (0.0, 0.0)))
    print("thrown way:", law.way is not None and law.way.thrown)
    law(0.3, ball_at((30.0, 15.0), (120.0, 0.0)))
    law.set_target((-60.0, 0.0))
    law(0.301, ball_at((30.0, 15.0), (120.0, 0.0)))
    start = law.way.at(0.0) if law.way is not None else None
    print("next way start", None if start is None else np.round(start[0], 2), "vel", None if start is None else np.round(start[1], 1), "a", np.round(law.a, 1))
