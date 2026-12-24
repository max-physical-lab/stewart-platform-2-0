"""python lab/lapstab.py runs.jsonl…: per path, ball and way the error of laps 1, 2, 3, 5, 10 (rms mm: median, worst), the largest distance, rails, tilt use; paired gain on the first way"""
import json, sys
import numpy as np
R = [json.loads(l) for f in sys.argv[1:] if f[0] != "-" for l in open(f) if l.startswith("{")]
for r in R:
    if "took" in r: print("#", r)
    if "error" in r: print("ERR", r["path"], r["truth"], r["seed"], r["way"], r["error"][-300:])
print("# not run, no time left:", sum("late" in r for r in R)); R = [r for r in R if "sets" in r]
key = lambda r: (r["path"], r["truth"], str(r["trap"]))
for k in dict.fromkeys(map(key, R)):
    G = [r for r in R if key(r) == k]; ways = list(dict.fromkeys(r["way"] for r in G)); ref = {r["seed"]: r for r in G if r["way"] == ways[0]}
    n = max(len(r["sets"][0]) for r in G); laps = [q for q in (1, 2, 3, 5, 10) if q <= n] if k[2] == "None" else list(range(5, n + 1))
    print(f"\n== {k[0]} {k[1]} trap {k[2]}  ({len(ref)} seeds)  rms mm of lap {laps}: median (worst)")
    for w in ways:
        g = [r for r in G if r["way"] == w]
        cell = []
        for q in laps:
            x = [r["sets"][0][q - 1][0] for r in g if len(r["sets"][0]) >= q and r["sets"][0][q - 1]]
            cell.append(f"{np.median(x):5.1f} ({max(x):4.1f})" if x else "   -        ")
        top = [r["sets"][0][n - 1][1] for r in g if r["sets"][0][n - 1]]
        last = [(r["sets"][0][n - 1][0], ref[r["seed"]]["sets"][0][n - 1][0]) for r in g if r["seed"] in ref and r["sets"][0][n - 1] and ref[r["seed"]]["sets"][0][n - 1]]
        gain = 100 * (1 - np.array([a / b for a, b in last])) if last else np.array([np.nan])
        rails = sum(r["rail"] is not None for r in g); begun = sum(r["rail"] is not None and r["rail"] < 3 and not r.get("on") for r in g)
        line = f"{w:14s} " + " ".join(cell) + f" | max {np.median(top) if top else float('nan'):4.1f}/{max(top) if top else float('nan'):4.1f} | rail {rails}/{len(g)} ({begun} in the start) | tilt {max(r.get('tilt', 0) for r in g)} rate {max(r.get('rate', 0) for r in g)} use {max(r.get('rate_use', 0) for r in g)} at limit {np.median([r.get('at_limit', 0) for r in g]):.2f}/{max(r.get('at_limit', 0) for r in g):.2f}"
        if w != ways[0]: line += f" | gain {np.median(gain):.0f} % [{np.percentile(gain, 10):.0f}, {np.percentile(gain, 90):.0f}] better {int((gain > 0).sum())}/{len(last)}"
        s = [(r["same"], r["other"]) for r in g if "same" in r]
        if s: line += f" | same {np.median([a for a, _ in s]):.1f} other {np.median([b for _, b in s]):.1f}"
        z = [r["size"] for r in g if "size" in r]
        if z: line += f" | c {np.median(z):.0f}/{max(z):.0f} mm drops {sum(r['learnt'].count('drop') for r in g)}"
        print(line)
        if len(g[0]["sets"]) > 1:
            m = max(len(r["sets"][1]) for r in g if len(r["sets"]) > 1); print(" " * 15 + "second start: " + " ".join(f"{np.median(x):5.1f} ({max(x):4.1f})" if (x := [r['sets'][1][q][0] for r in g if len(r['sets']) > 1 and r['sets'][1][q]]) else "  -" for q in range(m)))
    if "-v" in sys.argv:
        for r in G:
            for q in r.get("trace", []): print("     ", r["way"], r["seed"], q)
        for r in G: print("  ", r["way"], r["seed"], "k", r["k"], "rho", r["rho"], "start", r.get("ramp"), "roll", r["roll"], "gain", r["gain"], "rail", r["rail"], [x and x[0] for x in r["sets"][0]], r.get("learnt"), r.get("c"))
