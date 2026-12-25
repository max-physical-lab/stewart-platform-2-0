"""What the geometry says of the plate past the certified cone: nominal gaps, joints and the error ball's verdict."""
import json
import sys
from collections import Counter
from multiprocessing import Pool
import numpy as np
from core import paths
from kin.tilt import tilt_pose
from space.runtime import Space

doc = json.load(open(paths.ASSETS / "motion_space.json"))
home = np.asarray(doc["home"]["pose"] if "pose" in doc["home"] else doc["home"]["home"], float)
s = Space()
print("home", home.tolist(), "margin", s.sp.margin, "err", {k: s.sp.err[k] for k in ("e", "rho")})


def ask(what, poses):
    least, past, touch, out, close, where = np.inf, 0.0, 0, 0, 0, Counter()
    for p in poses:
        s.reset()
        if s.check(p) is not None:
            out += 1
        s.reset()
        r = s.report(p)
        if "reach" in r:
            close += 1
            continue
        for x in r["pairs"]:
            least = min(least, x["d"])
            where[f"{x['a']}~{x['b']}"] += 1
        touch += any(x["d"] <= 0 for x in r["pairs"])
        for j in r["joints"]:
            past = max(past, j["past"])
            where[f"joint {j['joint']}"] += 1
    gap = "over the margin" if least == np.inf else f"{least:.2f} mm"
    return (f"{what}: of {len(poses)} poses, outside with the error ball {out}; nominal: least gap {gap}, touching {touch}, joints past by at most {past:.2f} deg, legs too short {close}; {where.most_common(3)}")


def row(job):
    name, mm, nudge = job
    ball = doc["home"]["balance"]["balls"][name]
    c = np.array([0.0, 0.0, ball["pivot"]])
    lean = ball["cap"] + np.degrees(mm / (s.sp.err["rho"] + ball["pivot"]))
    x = np.array([nudge, 0, 0, 0, 0, 0])
    return ask(f"{name} {mm} mm past the cap ({lean:.2f} deg), nudge {nudge} mm", [tilt_pose(home, c, lean, a) + x for a in range(0, 360, 5)])


if __name__ == "__main__":
    name = sys.argv[1]
    jobs = [(name, mm, 0.0) for mm in (0.0, 0.75, 1.5, 3.0, 4.5, 6.4, 8.1)] + [(name, mm, 6.0) for mm in (0.0, 6.4)]
    with Pool(4) as pool:
        for line in pool.imap(row, jobs, chunksize=1):
            print(line, flush=True)
