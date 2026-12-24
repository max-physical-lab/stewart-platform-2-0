import json, sys, numpy as np
rows = [r for f in sys.argv[1:] for r in json.load(open(f))]; names = list(dict.fromkeys(r["name"] for r in rows)); lates = sorted({r["late"] for r in rows}); tags = list(dict.fromkeys(r["tag"] for r in rows))
pc = lambda x, q: np.percentile(x, q) if len(x) else float("nan")
for late in lates:
    for tag in tags:
        print(f"--- {tag} late {late*1e3:.0f} ms")
        for n in names:
            R = [r for r in rows if r["name"] == n and r["late"] == late and r["tag"] == tag]
            if not R: continue
            hit = sum(r["contact"] for r in R if "contact" in r); s = f"{n:14s} n {len(R):3d} "
            if tag[0] in "HMKLWS":
                bk = [r["back"] if r["back"] is not None else 9. for r in R]; far = [r["far"] for r in R]
                s += f"contact {hit:2d} | far p50 {pc(far,50):5.1f} p90 {pc(far,90):5.1f} max {max(far):5.1f} | back20 p50 {pc(bk,50):.2f} p90 {pc(bk,90):.2f} >1.5s {sum(b > 1.5 for b in bk):2d} | end p50 {pc([r['end'] for r in R],50):5.1f} p90 {pc([r['end'] for r in R],90):5.1f} | bias p50 {pc([r['bias'] for r in R],50):4.0f} max {max(r['bias'] for r in R):4.0f} verr {pc([r['verr'] for r in R],50):3.0f}"
                if tag[0] in "MLS": b10 = [r["back10"] if r["back10"] is not None else 9. for r in R]; s += f" | back10 p50 {pc(b10,50):.2f} p90 {pc(b10,90):.2f}"
                if tag[0] == "M": s += f" over_out p50 {pc([r['over_out'] for r in R],50):.1f} max {max(r['over_out'] for r in R):.1f}"
                if tag == "S": s += " | bias off the lean at .3 .5 1 2 4 5.8 s: " + " ".join(f"{np.median([r['berr'][i] for r in R]):.0f}" for i in range(6)) + f" of {R[0]['true']}"
            elif tag[0] in "RT":
                e = np.concatenate([r["ends"] for r in R]); q = [x if x is not None else 9. for r in R for x in r["settles"]]
                s += f"contact {hit} | end p50 {pc(e,50):.2f} mean {e.mean():.2f} p90 {pc(e,90):.2f} max {e.max():.1f} | in10 p50 {pc(q,50):.2f} p90 {pc(q,90):.2f} never {sum(x == 9. for x in q)}/{len(q)} | far {max(r['far'] for r in R):.0f}"
            elif tag == "F":
                for sh in (("circle", 4), ("circle", 2.5), ("figure8", 4)): Q = [r for r in R if (r["shape"], r["per"]) == sh]; s += f"| {sh[0]} {sh[1]}: rms {np.mean([r['rms'] for r in Q]):.1f} max {max(r['emax'] for r in Q):.1f} "
                s += f"contact {hit}"
            elif tag == "J": s += f"tilt rms {np.mean([r['tilt_rms'] for r in R]):.3f} deg rate rms {np.mean([r['rate_rms'] for r in R]):.2f} deg/s | end {pc([r['end'] for r in R],50):.2f} rmax {max(r['rmax'] for r in R):.1f}"
            print(s)
