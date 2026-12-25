"""lab/miss.py LAW TEST SEEDS TRUTH: of each missed point, the distance every 0.15 s and whether the ball was said to lie (a letter: . rolling, L lies and pushed, S still)"""
import sys
sys.path.insert(0, "lab")
import numpy as np, fast
import calm, land
law, test, seeds, truth = sys.argv[1:5]
lo, _, hi = seeds.partition("-")
marks = []
orig = calm.Calm._want
def want(self, t, est):
    u = orig(self, t, est)
    marks.append((t, "." if self.lies is None else "S" if self.still else "L" if self.way is None else "w"))
    return u
calm.Calm._want = want
origl = land.Land._want
def wantl(self, t, est):
    u = origl(self, t, est)
    marks.append((t, "p" if self.push is not None else "S" if self.lies is not None else "d" if self.down else "."))
    return u
land.Land._want = wantl
allp = []
for s in range(int(lo), int(hi or lo) + 1):
    marks.clear()
    v, r, t0 = fast.fly(law, test, s, truth, keep=True)
    allp += v["points"]
    prog = fast.balltests.program(test, s)
    mt = np.array([m[0] for m in marks]) - t0
    t = r[:, 0] - t0
    for i, (p, (a, x, y)) in enumerate(zip(v["points"], prog.targets)):
        if p[0] == "ok": continue
        b = prog.targets[i + 1][0] if i + 1 < len(prog.targets) else 24.0
        out = []
        for q in np.arange(a + 0.45, b, 0.15):
            k = np.searchsorted(t, q)
            if k >= len(t): break
            m = marks[min(np.searchsorted(mt, q), len(marks) - 1)][1] if len(marks) else " "
            out.append(f"{np.hypot(r[k,1]-x, r[k,2]-y):.0f}{m}")
        print(s, i, p, " ".join(out))
print(fast.missed([{"points": allp}]))
