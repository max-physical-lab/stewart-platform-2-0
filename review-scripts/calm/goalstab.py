"""python goalstab.py FILE...: G1 and G2 by host: runs passed, and over the points of the runs that were judged in time (each seed's last)"""
import json, sys
import numpy as np
rows = {}
for p in sys.argv[1:]:
    for line in open(p):
        r = json.loads(line)
        rows[r["test"], r["host"], r["seed"]] = r
for test in ("G1", "G2"):
    for host in dict.fromkeys(k[1] for k in rows):
        q = [r for k, r in sorted(rows.items(), key=lambda x: x[0]) if k[:2] == (test, host)]
        good = [r for r in q if r["void"] is None and not r["late"]]
        if not good:
            print(test, host, "none of", len(q)); continue
        pts = [x for r in good for x in r["points"]]
        kept = [x["settle"] is not None and x["settle"] <= 1.5 for x in pts]
        out, sway = np.array([x["out_mm"] for x in pts]), np.array([x["sway"] for x in pts])
        st = [x["settle"] for x in pts if x["settle"] is not None]
        print(f"{test} {host:5s} runs {sum(bool(r['ok']) for r in good)}/{len(good)} (void or late {len(q) - len(good)})  points {sum(kept)}/{len(pts)}  within 10 mm for good: median {np.median(st):.2f} s, never {len(pts) - len(st)}"
              f"  after 1.5 s farthest: median {np.median(out):.1f} worst {out.max():.1f} mm  sway deg: rms {np.sqrt((sway**2).mean()):.2f} median {np.median(sway):.2f} worst {sway.max():.2f}  rail {sum(r['rail'] or 0 for r in good)}")
