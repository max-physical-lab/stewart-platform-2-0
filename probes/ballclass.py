"""PROBE. Which balls a law cannot handle: tests of the quick simulator over a grid of rolling drag, breakaway and unevenness (deg), and k and radius.
python probes/ballclass.py TESTS SEEDS [-j N] -o FILE"""
import argparse, json, math, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
import numpy as np
import fast

T = lambda d: math.tan(math.radians(d))
GRID = [(r, b, w, 0.55, 33.5) for r in (0.2, 1.0, 2.0, 3.2) for b in (1.5, 3.5, 5.5, 7.5) if b >= r for w in (0.0, 1.2, 2.4)] + [(1.0, 5.5, 1.2, k, a) for k in (0.4, 1.13) for a in (20.0, 34.0)]


EDGE = [(r, b, w, 0.55, 33.5) for r in (0.5, 1.5) for b in (6.0, 6.5, 7.0, 7.5) for w in (0.8, 1.6, 2.4)]

# the ordinary balls: no harder to start than 4 deg, no rougher than the bench's tennis ball
USUAL = [(r, b, w, 0.55, 33.5) for r in (0.5, 1.0, 1.7, 3.0) for b in (1.5, 2.5, 4.0) if b >= r for w in (0.5, 1.0, 1.6)]


def job(a):
    g, test, seed, level = a
    r, b, w, k, R = g
    spec = f"tennis:roll={T(r) * R / 1e3:.6g},roll_s={T(b) * R / 1e3:.6g},relief={T(w):.6g},k={k},radius={R / 1e3}" if r else "tennis"
    v = fast.fly("main", test, seed, spec, level=level)
    return {"g": g, "test": test, "seed": seed, "ok": v["ok"], "void": v["void"], "points": v["points"], "rest": v["rest"], "rail": (v.get("rail") or {}).get("contacts"), "path": v.get("path"),
            "back": [q["back_s"] for q in v.get("pushes") or []], "fail": v.get("fail")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("tests"); ap.add_argument("seeds"); ap.add_argument("-j", type=int, default=4); ap.add_argument("-o", required=True); ap.add_argument("--edge", action="store_true"); ap.add_argument("--usual", action="store_true"); ap.add_argument("--tennis", action="store_true"); ap.add_argument("--level", type=float, default=None)
    a = ap.parse_args()
    lo, _, hi = a.seeds.partition("-")
    if a.edge:
        GRID = EDGE
    if a.tennis:
        GRID = [(0, 1.7, 1.6, 0.55, 33.5)]  # the bench's ball as it is in hw/ball.py
    if a.usual:
        GRID = USUAL
    level = None if a.level is None else (a.level, 0.0)
    jobs = [(g, t, s, level) for g in GRID for t in a.tests.split(",") for s in range(int(lo), int(hi or lo) + 1)]
    from multiprocessing import get_context
    with get_context("spawn").Pool(a.j) as ex:
        res = list(ex.imap(job, jobs, chunksize=2))
    with open(a.o, "w") as f:
        f.writelines(json.dumps(v, default=float) + "\n" for v in res)
    good = [v for v in res if v["void"] is None]
    print("all:", {t: f"{sum(v['ok'] for v in good if v['test'] == t)}/{sum(v['test'] == t for v in good)} of {sum(v['test'] == t for v in res)}" for t in a.tests.split(",")}, "rail", sum(bool(v["rail"]) for v in res), "stuck > 15 mm", sum(x > 15 for v in res for n, x in v["points"] if n == "stuck"), "of", sum(len(v["points"]) for v in res),
          "voids", sorted({" ".join(w for w in v["void"].split() if not any(c.isdigit() for c in w)) for v in res if v["void"]}))
    print("roll brk relief k R | passed, void | points stuck (mm) | rail | rest p50/max mm | F max mm | pushes never back")
    for g in GRID:
        some = [v for v in res if v["g"] == g]
        pts = [p for v in some for p in v["points"]]
        stuck = [round(x) for n, x in pts if n == "stuck"]
        rest = [r[1] for v in some for r in v["rest"]] or [math.nan]
        F = [v["path"]["max_mm"] for v in some if v["path"] and v["path"].get("max_mm") is not None]
        back = [q for v in some for q in v["back"]]
        print(*g, "|", f"{sum(v['ok'] for v in some)}/{len(some)} v{sum(v['void'] is not None for v in some)}", "|", f"{len(stuck)}/{len(pts)}", stuck[:8], "|", sum(bool(v["rail"]) for v in some), "|", f"{np.median(rest):.1f}/{max(rest):.0f}", "|", [round(x) for x in F], "|", f"{sum(x is None for x in back)}/{len(back)}")
