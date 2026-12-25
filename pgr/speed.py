import glob, json, sys
import numpy as np
W = 0.12
def slope(t, x, a, b):
    w = (t >= a - 1e-6) & (t <= b + 1e-6)
    return float(np.polyfit(t[w], x[w], 1)[0]) if w.sum() > 2 else np.nan
for d in sys.argv[1:]:
    out, rows = [], [json.loads(l) for f in glob.glob(f"{d}/*.jsonl") for l in open(f)]
    asked = {r["seed"]: r["pushes"] for r in rows}
    for f in glob.glob(f"{d}/*.npz"):
        z = np.load(f)
        for k in z.files:
            seed, n = map(int, k.split("_"))
            t, along, *_ = z[k]
            v = z[k][3]
            p = (t >= 0) & (along >= 0)
            if not p.any():
                out.append((seed, n, np.nan, np.nan, np.nan, np.nan, np.nan, asked[seed][n]["mm_s"])); continue
            th = float(t[p.argmax()])
            j = max(slope(t, along, s, s + W) for s in t[(t >= th - W) & (t <= th + W)])
            before = slope(t, along, th - W, th)
            mid, after = slope(t, along, th - W / 2, th + W / 2), slope(t, along, th, th + W)
            pk = float(v[(t >= th) & (t <= th + 0.3)].max())
            out.append((seed, n, j, before, mid, after, pk, asked[seed][n]["mm_s"], along[p.argmax()]))
    a = float(asked[rows[0]["seed"]][0]["asked_mm_s"])
    m = np.array([[float(x) if x is not None else np.nan for x in o[2:8]] for o in out]) / a
    print(d.split("/")[-1], "asked", a, "pushes", len(out), "void", sum(r["void"] is not None for r in rows), "ok", sum(bool(r["ok"]) for r in rows), "of", len(rows))
    for name, c in zip(("judge (truth)", "0.12 s before let-go", "around", "0.12 s after let-go", "peak after", "judge (camera)"), m.T):
        q = np.nanpercentile(c, [5, 50, 95])
        print(f"   {name:22s} 5/50/95 %: {q[0]:.2f} {q[1]:.2f} {q[2]:.2f}   under 0.75: {np.sum(c < 0.75)}  over 1.25: {np.sum(c > 1.25)}")
    w = m[:, 5] >= 0.75
    print("   counted as the level's push (camera >= 0.75) but under 0.75 around the let-go:", int(np.sum(w & (m[:, 2] < 0.75))), ", after it:", int(np.sum(w & (m[:, 3] < 0.75))), "of", int(w.sum()))
    runs = {}
    for o in out: runs.setdefault(o[0], []).append((o[6] / a, o[7] / a if o[7] else 0, o[4] / a))
    ok = {r["seed"]: bool(r["ok"]) for r in rows}
    print("   runs that passed:", sum(ok.values()), "; of them with a push whose peak true speed after the let-go is under 0.75:", sum(ok[s] and any(not p[0] >= 0.75 for p in ps) for s, ps in runs.items()), "; under 0.5:", sum(ok[s] and any(not p[0] >= 0.5 for p in ps) for s, ps in runs.items()))
    tilt = []
    for f in glob.glob(f"{d}/*.npz"):
        z = np.load(f)
        for k in z.files:
            t, along = z[k][0], z[k][1]; p = (t >= 0) & (along >= 0)
            if p.any(): i = int(np.argmax(t >= 0)); tilt.append(z[k][7][i])
    q = np.percentile(tilt, [5, 50, 95]); print(f"   tilt along the push at the let-go: 5/50/95 % {q[0]:.1f} {q[1]:.1f} {q[2]:.1f} deg (minus: it brakes)")
