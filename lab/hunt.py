"""lab/hunt.py SEED N OUT [-j J] [--base k=v,…] [--sd S]: N laws drawn round the base, each flown over the same balls -> a line of its numbers"""
import argparse, json, sys, time
sys.path.insert(0, "lab")
import numpy as np
import nb
ACT = dict(meas=.3, accel=30, sg=350, sf=250, vs=8, win=.1, vlie=8, slie=25, out=.8, gup=100, says=.8, lam=.4, wcr=.25, vcr=3, rcr=.4, scale=1.5, d0=120, f0=120, qf=10, qd=5,
           kd=1, e0=15, vc=50, nc=5, tc=.05, rampw=4000, one=4000, fsd=.3, win2=.2, vl2=3, e=4, v=100, u=100, plan=.5, plan_jerk=.4, near=9.5)
STILL = ("near", "plan", "kd", "win")  # drawn half as wide
SUITE = [("tennis", "G1", 60), ("tennis", "G2", 60), *(("tennis", t, 12) for t in ("G3", "G6", "H1", "H2", "H6", "F1", "F3", "F5", "F2gap", "G3gap")),
         ("rand", "G1", 24), ("rand", "G2", 24), *(("rand", t, 12) for t in ("G4", "H1", "H3", "H6", "F1", "F3", "F5")),
         *(("free", t, 8) for t in ("G1", "G3", "H3", "F3"))]


def name(o):
    o = dict(o)
    o["e1"] = o["e0"] / 3
    o |= {k: v for k, v in dict(vd=0, fmin=1, net=2, nsd=99, ekf=1).items() if k not in o}
    return ",".join(f"{k}={v:.5g}" for k, v in o.items())


def numbers(res):
    out = {}
    for tr in ("tennis", "rand", "free"):
        R = [v for v in res if v["truth"] == tr]
        p = [q for v in R for q in v["points"]]
        r = np.array([x for v in R for x in v["rest"]])
        ok = lambda m: float(np.mean([v["ok"] for v in R if v["test"] in m]))
        kinds = sorted({v["test"] for v in R})
        out[tr] = dict(points=np.mean([q[0] == "ok" for q in p]), G12=ok(("G1", "G2")), G=ok([k for k in kinds if k[0] == "G" and k not in ("G1", "G2")]), H=ok([k for k in kinds if k[0] == "H"]),
                       F=ok([k for k in kinds if k[0] == "F"]), rails=sum(bool(v.get("rail", {}).get("contacts")) for v in R), rest=np.median(r[:, 1]), plate=np.median(r[:, 2]), plate90=np.percentile(r[:, 2], 90),
                       rms=np.median([v["path"]["rms_mm"] for v in R if v.get("path") and v["path"]["rms_mm"]]))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", type=int); ap.add_argument("n", type=int); ap.add_argument("out"); ap.add_argument("-j", type=int, default=1)
    ap.add_argument("--base", default=""); ap.add_argument("--sd", type=float, default=0.25); ap.add_argument("--secs", type=float, default=270)
    ap.add_argument("--only", default="", help="these changes of the base instead of draws, k=v,…;…"); ap.add_argument("--times", type=int, default=1)
    a = ap.parse_args()
    base = ACT | {q.split("=")[0]: float(q.split("=")[1]) for q in a.base.split(",") if q}
    rng = np.random.default_rng(a.seed)
    began = time.time()
    from multiprocessing import get_context
    with get_context("spawn").Pool(a.j) as ex, open(a.out, "w") as f:
        only = [{q.split("=")[0]: float(q.split("=")[1]) for q in x.split(",") if q.strip()} for x in a.only.split(";")] if a.only else []
        for i in range(len(only) or a.n):
            if time.time() - began > a.secs:
                break
            z = rng.normal(0, a.sd, len(base)) if (i or a.seed) else np.zeros(len(base))
            o = {k: v * float(np.exp(q * (0.5 if k in STILL else 1))) for (k, v), q in zip(base.items(), z)}
            if only:
                o = base | only[i]
            res = list(ex.imap_unordered(nb.job, [(name(o), t, s, tr) for tr, t, m in SUITE for s in range(0, m * a.times)], chunksize=4))
            f.write(json.dumps(dict(law=only[i] if only else o, z=list(z)) | numbers(res), default=float) + "\n"); f.flush()
