"""test_ballplay's base that leans 2.1 deg: how level it is left, for each way of the lean."""
import sys, math, json, inspect; sys.path[:0] = ["."]
import numpy as np, tests.test_balance_ending as t
from pathlib import Path
rj = json.loads(Path("web/assets/rig.json").read_text())
for w in (0.0, 37.0, 160.0, 150.0, 155.0, 158.0, 162.0, 165.0, 170.0, 80.0, 120.0, 200.0, 240.0, 280.0, 320.0):
    l, y = 6327.0 * math.sin(math.radians(2.1)), math.radians(w)
    b = t.Bench(rj, xy=(60.0, 0.0), lean=(l * math.cos(y), l * math.sin(y)), drag=113.0); b.run(2.0); b.end(); b.run(4.0)
    left = t.ball_accel(b.host.setpoint, t.BALL.k) + b.lean; ok = np.hypot(*left) < 113.0 and b.track[-1][3] == 0.0 and np.hypot(*b.p) <= t.REST_MM
    print(w, "ok  " if ok else "FAIL", "left", round(float(np.hypot(*left))), "of 113; rolls", b.track[-1][3], "off", round(float(np.hypot(*b.p)), 1), "of", t.REST_MM, flush=True)
