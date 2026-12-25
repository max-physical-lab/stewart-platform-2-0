"""lab/nbmiss.py LAW TESTS SEEDS TRUTH [ALL]: each missed point's distance from its target every 0.1 s from 0.5 s on (L: said to lie)"""
import sys
sys.path.insert(0, "lab")
import nb, numpy as np
law, tests, seeds, truth = sys.argv[1:5]
lo, _, hi = seeds.partition("-")
for te in tests.split(","):
    for s in range(int(lo), int(hi or lo) + 1):
        v, r, base = nb.fly("" if law == "-" else law, te, s, truth, keep=True)
        t = r[:, 0] - base
        pr = nb.balltests.program(te, s)
        for i, (p, (a, x, y)) in enumerate(zip(v["points"], pr.targets)):
            if p[0] == "ok": continue
            b = pr.targets[i + 1][0] if i + 1 < len(pr.targets) else pr.secs
            k = np.searchsorted(t, np.arange(a + 0.5, b, 0.1))
            k = k[k < len(t)]
            print(te, s, i, a, p, " ".join(f"{np.hypot(r[j,1]-x, r[j,2]-y):.0f}{'L' if r[j,14] else ''}" for j in k))
