import random, numpy as np
from tests import test_balance_heard as H
import tests.conftest as C
f = C.rig_json; rig = (getattr(f, "__wrapped__", None) or f.__pytest_wrapped__.obj)()
rms = lambda x: float(np.sqrt(np.mean(np.square(x))))
s = H.Rolling(rig); s.run(0.5); s.sped.clear(); s.run(1.0); print("followed: speed rms", round(rms(s.sped), 2), "worst", round(max(s.sped), 2))
s = H.Rolling(rig); s.run(0.5); s.silent(); s.run(0.3); print("silent: speed rms", round(rms(s.sped), 2), "worst", round(max(s.sped), 2), "read", round(max(s.read), 3))
for t0 in (0.3, 0.7, 1.0, 1.5):
    s = H.Rolling(rig); s.run(t0); s.silent(); s.run(0.3); print("  silent from", t0, "speed rms", round(rms(s.sped), 2), "worst", round(max(s.sped), 2))
for lost in (0.0, 0.7, 1.0):
    for seed in (1, 2, 3):
        s, rnd = H.Held(rig), random.Random(seed); s.run(0.1); s.d.tape = False; far = []
        for _ in range(round(4.0 / (H.STRIDE * H.P))): s.d.telemetry = rnd.random() >= lost; s.run(H.STRIDE * H.P); far.append(float(np.hypot(*s.x)))
        print("lost", lost, "farthest", round(max(far), 1), "after 2 s", round(max(far[100:]), 2), "last", round(far[-1], 2))
