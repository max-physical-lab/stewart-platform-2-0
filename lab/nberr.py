"""lab/nberr.py LAWS TESTS SEEDS TRUTH: how far the filter is off, by the ball's speed, while the law is told the pull (so all fly alike)"""
import sys
sys.path.insert(0, "lab")
import nb, numpy as np
laws, tests, seeds, truth = sys.argv[1:5]
lo, _, hi = seeds.partition("-")
B = ((0, 2), (2, 10), (10, 25), (25, 60), (60, 150), (150, 1e9))
print(" " * 30 + " | ".join(f"{a:>5}-{b:<14.0f}" for a, b in B) + "  (rms v mm/s; pull median/p90 mm/s²; lies %)")
for l in laws.split(";"):
    A = [[] for _ in B]
    for te in tests.split(","):
        for s in range(int(lo), int(hi or lo) + 1):
            _, r, base = nb.fly(l.strip() + (",oracle=1" if l.strip() else "oracle=1"), te, s, truth, keep=True)
            r = r[r[:, 0] > base]
            v = np.hypot(r[:, 3], r[:, 4])
            e = np.column_stack([np.hypot(*(r[:, 9:11] - r[:, 3:5]).T), np.hypot(*(r[:, 11:13] - r[:, 15:17]).T), r[:, 14]])
            for i, (a, b) in enumerate(B):
                A[i].append(e[(v >= a) & (v < b)])
    out = []
    for a in A:
        x = np.concatenate(a)
        out.append(f"{np.sqrt((x[:,0]**2).mean()):4.0f} {np.median(x[:,1]):4.0f}/{np.percentile(x[:,1],90):3.0f} {100*x[:,2].mean():3.0f}%" if len(x) > 10 else " " * 18)
    print(f"{l:30.30s}" + " | ".join(out), flush=True)
