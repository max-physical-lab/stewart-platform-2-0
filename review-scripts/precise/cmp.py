"""python cmp.py FILE.jsonl...: one line a test, truth and variant: rms and most of each seed (x: failed, L: lost)"""
import sys, json, collections
R = [json.loads(l) for f in sys.argv[1:] for l in open(f) if l.startswith("{")]
G = collections.OrderedDict()
for r in R: G.setdefault((r["test"], r["truth"].split(":")[0], r["late"]), collections.OrderedDict()).setdefault(r["variant"], []).append(r)
for k, V in G.items():
    print(f"-- {k[0]} {k[1]} late {1e3*k[2]:.0f}")
    for v, g in V.items():
        g.sort(key=lambda r: r["seed"]); c = []; rms = []
        for r in g:
            p = r.get("path")
            if "error" in r: c.append(" err "); continue
            if not p: c.append("  L  "); rms.append(99); continue
            c.append(f"{p['rms_mm']:4.1f}/{p['max_mm']:<4.0f}{' ' if r['ok'] else 'x'}"); rms.append(p["rms_mm"])
        rms.sort(); print(f"   {v:12s} ok {sum(bool(r.get('ok')) for r in g):2d}/{len(g)} med {rms[len(rms)//2] if rms else 0:4.1f} |", " ".join(c))
