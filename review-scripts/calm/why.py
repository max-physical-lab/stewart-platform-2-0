"""python why.py N OUT.jsonl NAME[=pose_late,input_late in ms] ...: the ball held at rest, all streams whole, N seeds; the ways the host reads a frame"""
import json, sys, time
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context

import calmsim
import numpy as np

if __name__ == "__main__":
    n, path = int(sys.argv[1]), sys.argv[2]
    ball = {"truth": "tennis:relief_seed={seed}"}
    jobs = []
    for how in sys.argv[3:]:
        name, _, late = how.partition("=")
        a, b = (float(x) / 1e3 for x in (late or "0,0").split(","))
        jobs += [dict(case="hold", T=12.0, seed=i, px=0.45, ball=ball, how=name, pose_late=a, input_late=b) for i in range(n)]
    t0 = time.time()
    with open(path, "a") as f, ProcessPoolExecutor(4, mp_context=get_context("spawn")) as ex:
        for r in ex.map(calmsim.run, jobs, chunksize=1):
            f.write(json.dumps(r) + "\n")
            f.flush()
    print(len(jobs), "runs", round(time.time() - t0), "s")
    rows = [json.loads(x) for x in open(path)]
    for how in dict.fromkeys(r["how"] for r in rows):
        s = np.array([r["sec"] for r in rows if r["how"] == how])
        print(f"{how:20s} rms {np.sqrt((s**2).mean()):.2f} worst second {s.max():.2f} median {np.median(s):.2f}")
