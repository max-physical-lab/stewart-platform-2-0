"""lab/isolate.py TEST SEED TRUTH T0 T1: the run around [T0, T1] s of the program: ball radius, distance to the path asked and to the way led, speed, whether the filter says the ball lies/holds, the held-ball push, and |u|."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import fast
from control import balltests

test, seed, truth, t0, t1 = sys.argv[1], int(sys.argv[2]), sys.argv[3], float(sys.argv[4]), float(sys.argv[5])
rec = []
orig = fast.make_law


def mk(name):
    law, nkf = orig(name)
    want = law._want

    def wrapped(t, dt, est):
        u = want(t, dt, est)
        rec.append((t, bool(est.get("lies", False)), bool(est.get("holds", False)), float(est.get("drag", 0.0)), float(law.push), float(np.hypot(*u))))
        return u

    law._want = wrapped
    return law, nkf


fast.make_law = mk
v, rows, base = fast.fly("main", test, seed, truth, keep=True)
fast.make_law = orig
p = balltests.program(test, seed).path
law, _ = orig("main")
import pickle

M = pickle.load(open(Path(__file__).parent / "machine.pkl", "rb"))
law.shape(M["limits"].omega, M["limits"].w_cap)
law.limits = M["limits"]
law.set_path(p, 0.0)
way = law.way
print(test, seed, truth, "ok" if v["ok"] else "--", v.get("fail"), "way", "asked" if way is p else f"averaged sigma={way.sigma:.3f}")
taus = rows[:, 0] - base
rec = np.array([(r[0] - base, *r[1:]) for r in rec], float) if rec else np.zeros((0, 6))
for i in range(0, len(rows), 20):
    tau = taus[i]
    if not (t0 <= tau <= t1):
        continue
    ball = rows[i, 1:3]
    da = float(np.hypot(*(ball - p.at(tau)[0])))
    dl = float(np.hypot(*(ball - way.at(tau)[0])))
    j = int(np.searchsorted(rec[:, 0], tau)) if len(rec) else 0
    lies, holds, drag, push, u = (rec[min(j, len(rec) - 1), 1:] if len(rec) else (0, 0, 0, 0, 0))
    print(
        f"{tau:6.2f} r={np.hypot(*ball):6.1f} dAsk={da:6.1f} dLed={dl:6.1f} v={np.hypot(*rows[i, 3:5]):6.0f} "
        f"{'LIES' if lies else '    '}{'HOLD' if holds else '    '} push={push:7.0f} drag={drag:5.0f} |u|={u:6.0f}"
    )
