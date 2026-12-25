"""PROBE (review of law-next). A ball that lies on a leaning plate is out of sight for 0.3 s and creeps meanwhile: what the filter has of its pull after the
first frame, and with the tilt of the oldest input it still has given to a frame that is taken for older than that. creep.py"""
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import numpy as np
from tests.test_ballfilter import DT, FRAME, Ball
import control.estimator as E, control.kfkernel as K
for tilt in (0.0, 150.0, 300.0):
    for gap in (0.2, 0.3, 0.45):
        for mm in (1.5, 3.0, 5.0):
            b = Ball(drag=113.0, hold=113.0, pull=lambda p: np.array([-tilt, 0.0])); a = lambda t: np.array([tilt, 0.0])
            b.run(1.5, tilt=a); lay = b.kf.lies
            p0 = b.p.copy(); n = round(gap / DT)
            for i in range(n):
                b.kf.predict(b.t, a(0)); b.t += DT; b.n += 1; b.p = p0 + np.array([mm * (i + 1) / n, 0.0])
            b.kf.predict(b.t, a(0)); at = b.kf._at; b.seen(); s = b.kf.state(); back = 1e3 * (b.kf._at - at)
            first = (s["pull"][0], s["vel"][0], s["lies"])
            for k in range(3):
                for _ in range(FRAME): b.kf.predict(b.t + DT, a(0)); b.t += DT; b.n += 1; b.p = b.p + np.array([mm / gap * DT, 0.0])
                b.seen()
            s = b.kf.state()
            print(f"tilt {tilt:4.0f} gap {gap:4.2f} crept {mm:3.1f} mm (lay {lay}): taken {back:5.0f} ms after its own instant | first frame: pull {first[0]:7.1f} (true {-tilt:5.0f}) speed {first[1]:6.1f} (true {mm / gap:4.1f}) lies {first[2]} | three later: pull {s['pull'][0]:7.1f} speed {s['vel'][0]:6.1f} lies {s['lies']}", flush=True)
