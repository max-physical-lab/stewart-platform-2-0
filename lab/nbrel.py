"""lab/nbrel.py LAW TESTS SEEDS TRUTH: each time a ball said to lie near its target is said to roll: what it truly did"""
import sys
sys.path.insert(0, "lab")
import nb, numpy as np
law, tests, seeds, truth = sys.argv[1:5]
lo, _, hi = seeds.partition("-")
out, on = [], []
for te in tests.split(","):
    for s in range(int(lo), int(hi or lo) + 1):
        v, r, base = nb.fly("" if law == "-" else law, te, s, truth, keep=True)
        t = r[:, 0] - base
        pr = nb.balltests.program(te, s)
        ta = np.array([q[0] for q in pr.targets]); xy = np.array([q[1:] for q in pr.targets])
        L = r[:, 14]
        for k in np.flatnonzero((L[:-1] != L[1:]) & (t[:-1] > 0)):
            i = np.searchsorted(ta, t[k], side="right") - 1
            if t[k] - ta[i] < 0.6: continue
            d = np.hypot(*(r[k, 1:3] - xy[i]))
            if d > 9.5: continue
            v = np.hypot(*r[k, 3:5]); net = r[k, 5:7] + r[k, 15:17]; err = np.hypot(*(r[k, 11:13] - r[k, 15:17]))
            e = xy[i] - r[k, 1:3]
            j = min(k + 60, len(r) - 1)  # 0.3 s on
            far = np.hypot(*(r[k:j, 1:3] - r[k, 1:3]).T).max()
            (out if L[k] else on).append((d, v, np.hypot(*net), err, net @ e / max(d, .1), far))
out, on = np.array(out), np.array(on)
P = lambda x: "/".join(f"{q:.0f}" for q in np.percentile(x, (10, 50, 90)))
print("said to lie:", len(on), "true speed", P(on[:, 1]), "net", P(on[:, 2]), "pull error", P(on[:, 3]))
print("said to roll:", len(out))
for n, w in (("true speed < 3", out[:, 1] < 3), ("3-10", (out[:, 1] >= 3) & (out[:, 1] < 10)), ("> 10", out[:, 1] >= 10)):
    o = out[w]
    if len(o): print(f"  {n:15s} {len(o):4d}: net {P(o[:,2])}, toward the target {P(o[:,4])}, pull error {P(o[:,3])}, went on (0.3 s) {P(o[:,5])} mm")
