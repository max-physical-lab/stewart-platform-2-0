"""LAB. python lab/cmp.py FILE... : a line a law and a kind of ball, from lab/tilt.py's rows"""
import json, sys
from collections import defaultdict
import numpy as np
D = defaultdict(list)
for f in sys.argv[1:]:
    for l in open(f):
        r = json.loads(l); D[(r["truth"], r["law"])].append(r)
def col(R, k): return np.array([x[k] if x.get(k) is not None else np.nan for x in R], float)
for (truth, law), rows in sorted(D.items()):
    T = defaultdict(list)
    for r in rows: T[r["test"]].append(r)
    ok = lambda t: f"{sum(bool(x.get('ok')) for x in T[t]):3}/{len(T[t]):<3}" if t in T else "   -   "
    rail = sum((x.get("rail") or 0) > 0 for t in T for x in T[t] if t[0] in "GHF")
    G = [q for t in ("G1", "G2") for x in T.get(t, []) for q in x.get("rests", [])]; R0 = [q for x in T.get("R", []) for q in x.get("rests", [])]
    N = [q for x in T.get("N40", []) for q in x.get("rests", [])]; P = [q for x in T.get("N300", []) for q in x.get("rests", [])]
    sw = col(G, "swing") > 0.2; still = ~sw
    line = f"{truth:7s}{law:44s} G1 {ok('G1')} G2 {ok('G2')} H1 {ok('H1')} H6 {ok('H6')} F1 {ok('F1')} rail {rail:2} err {sum('error' in r for r in rows)}"
    if G: line += f" | swing {100 * sw.mean():4.0f}% late>10 {100 * np.nanmean(col(G, 'late_mm') > 10):3.0f}% rate still {np.nanmedian(col(G, 'rate')[still]) if still.any() else np.nan:4.1f} wobble {np.nanmedian(col(G, 'wobble')):.1f}"
    if R0: line += f" | rest: swing {100 * np.mean(col(R0, 'swing') > 0.2):3.0f}% rate {np.nanmedian(col(R0, 'rate')):4.1f} far {np.nanmax(col(R0, 'late_mm')):3.0f}"
    if N: line += f" | knock 40: far {np.median(col(N, 'far')):4.1f}/{np.percentile(col(N, 'far'), 95):4.1f}"
    if P: line += f" | 300: far {np.median(col(P, 'far')):4.0f}/{np.percentile(col(P, 'far'), 95):4.0f} back {np.median(col(P, 'back')):.2f}/{np.percentile(col(P, 'back'), 90):.2f} over 120: {int((col(P, 'far') > 120).sum())}"
    print(line)
