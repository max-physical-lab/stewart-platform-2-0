"""lab/q.py LAW TEST SEEDS TRUTH: one line a run"""
import sys
sys.path.insert(0, "lab")
import numpy as np, fast
law, test, seeds, truth = sys.argv[1:5]
lo, _, hi = seeds.partition("-")
res = []
for s in range(int(lo), int(hi or lo) + 1):
    v = fast.fly(law, test, s, truth)
    v["settle"] = [e.get("settle_s") for e in v.get("steps", {}).get("each", [])] if test in ("G1", "G2") else None
    res.append(v)
    w = {k: x for k, x in (v.get("fail") or {}).items() if k in ("why", "at_s", "out_mm", "value", "rms_mm")}
    print(s, "ok" if v["ok"] else "--", v["void"] or "", w, "out", v.get("out_mm"), "settle", v["settle"], "rest med", [r[1] for r in v["rest"]], "plate", [r[2] for r in v["rest"]])
print(fast.table(res))
