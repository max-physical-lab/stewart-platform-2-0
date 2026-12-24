import sys, json, statistics as st, collections
R = [json.loads(l) for f in sys.argv[1:] for l in open(f) if l.startswith("{")]
G = collections.OrderedDict()
for r in R: G.setdefault((r["test"], r["truth"].split(":")[0] if r["truth"].startswith("rand") else r["truth"], r["late"], r["variant"]), []).append(r)
for k, g in G.items():
    e = [r for r in g if "error" in r]; g = [r for r in g if "error" not in r]
    if not g: print(*k, "ERR", e[0]["error"]); continue
    p = [r["path"] for r in g if r["path"]]; s = ""
    if p: s = "rms med %5.1f worst %5.1f | max med %5.1f worst %5.1f | lag %s" % (st.median(x["rms_mm"] for x in p), max(x["rms_mm"] for x in p), st.median(x["max_mm"] for x in p), max(x["max_mm"] for x in p), [x["lag_ms"] for x in p][:5])
    elif g[0]["steps"]: s = json.dumps({a: b for a, b in g[0]["steps"].items() if a != "each"})[:200]
    print(f"{k[0]:4s} {k[1]:8s} late {1e3*k[2]:3.0f} {k[3]:14s} ok {sum(r['ok'] for r in g)}/{len(g)} {s} crank {max(r['crank'][0] for r in g)} {max(r['crank'][1] for r in g)} th {[r['th'] for r in g][:3]} true {[(r['rho'], r['gain']) for r in g][:3]}", f"ERR {len(e)}" if e else "")
if "-v" in sys.argv:
    for r in R:
        if not r.get("ok"): print(r["test"], r["variant"], r["truth"], r["seed"], r.get("said", r.get("error"))[:200])
