import glob, json, sys
import numpy as np
for d in sys.argv[1:]:
    rows = {r["seed"]: r for f in glob.glob(f"{d}/*.jsonl") for r in map(json.loads, open(f))}
    n = weak_c = weak_l = 0; runs_c, runs_l = set(), set(); late = []; pts = []
    for f in glob.glob(f"{d}/*.npz"):
        z = np.load(f)
        for k in z.files:
            s, m = map(int, k.split("_")); t, along, v = z[k][0], z[k][1], z[k][3]; a = rows[s]["pushes"][m]["asked_mm_s"]
            c = np.where(along >= 0)[0]
            if not len(c): weak_c += 1; runs_c.add(s); runs_l.add(s); weak_l += 1; continue
            tc = t[c[0]]; tl = max(tc, 0.0); n += 1; late.append(tl - tc); pts.append(along[np.argmax(t >= tl)])
            pc, pl = v[(t >= tc) & (t <= tc + .3)].max() / a, v[(t >= tl) & (t <= tl + .3)].max() / a
            weak_c += pc < .75; weak_l += pl < .75
            runs_c |= {s} if pc < .75 else set(); runs_l |= {s} if pl < .75 else set()
    void = {s for s, r in rows.items() if r["void"] is not None}
    print(d.split("/")[-1], f"runs {len(rows)}, void by the judge {len(void)}; pushes with a peak true speed < 0.75 within 0.3 s of the crossing {weak_c} (runs {len(runs_c)}, with the judge's {len(runs_c | void)}), of the let-go {weak_l} (runs {len(runs_l)}, with the judge's {len(runs_l | void)}); let-go after the crossing by 50/95 % {np.percentile(late, 50):.2f}/{np.percentile(late, 95):.2f} s, at {np.percentile(pts, 50):.0f}/{np.percentile(pts, 95):.0f} mm")
