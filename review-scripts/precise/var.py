"""H's pushes on the player's own bench under variants of the learning: the speed through the centre against the one asked, and how far the ball goes (lab)."""
import math, numpy as np, control.estimator as E, control.balancer as B
from control.balltests import program, PUSH_EVERY_S, BACK_S
from control.reference import Path
from core.rig import rig_of
from tests.test_ballplay import Bench, pushed, DT
want = B.Balancer._want
def law_on_paths(self, t, est):
    self._way(t, est)
    return want(self, t, est if isinstance(self.way, Path) else {**est, "roll": 0.0})
V = {"as is": {}, "law off, filter told": dict(law=True), "free 1": dict(free=1.0), "free 2": dict(free=2.0), "free 4": dict(free=4.0), "none": dict(free=1e9)}
for n, o in V.items():
    E.ROLL_FREE_S = o.get("free", 0.3); B.Balancer._want = law_on_paths if o.get("law") else want; row = []
    for late in (0.0, 0.015, 0.04):
        for test in ("H1", "H3", "H6"):
            b = Bench(rig_of(), late=late, drag=113.0); told, track = pushed(b, test, PUSH_EVERY_S - 0.1); (_, at, vx, vy) = told[3]; asked = math.hypot(vx, vy)
            way = track[:, 1:3] @ [vx / asked, vy / asked]; k = int(np.argmax((track[:, 0] > at) & (way >= 0))); r = np.hypot(track[k:, 1], track[k:, 2])
            row.append(f"{test}@{1e3*late:.0f} {track[k, 3] / asked:.2f} far {r.max():.0f} back {r[int(BACK_S / DT):].max():.0f} ({b.bal.est.roll:.0f})")
    print(f"{n:22s}", " | ".join(row), flush=True)
