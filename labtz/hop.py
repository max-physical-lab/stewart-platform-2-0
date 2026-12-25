"""hop.py TESTS SEEDS [N]: the tilt's acceleration by bands and the following error, without and with the camera's hops (a30a's generator)."""
import sys, os, math, time
from multiprocessing import get_context
os.environ.setdefault("NOISE_PX", "0.06,0.06")
sys.path[:0] = [".", "labtz"]
import numpy as np
import tilth as T
from hops import Hops
def one(a):
    test, seed, hops, truth = a
    real, T.HOP = T.HOP, (0.0, 0.0, 0.0)
    h = Hops(seed, scale=hops)
    dq = T.deque
    class Q(dq):
        def append(self, f):
            if isinstance(f, tuple) and len(f) == 3: f = (f[0], f[1], h(f[2]))
            super().append(f)
    T.deque = Q
    v, rows, base = T.fly("main", test, seed, truth, keep=True)
    T.deque = dq
    return a, v
if __name__ == "__main__":
    tests, seeds, n = sys.argv[1].split(","), range(int(sys.argv[2])), int(sys.argv[3]) if len(sys.argv) > 3 else 1
    jobs = [(t, s, h, tr) for t in tests for h in (0.0, 1.0) for tr in ("tennis:relief=0.0203",) for s in seeds]
    t0 = time.time()
    res = list(map(one, jobs)) if n == 1 else get_context("fork").Pool(n).map(one, jobs, chunksize=1)
    for t in tests:
        for h in (0.0, 1.0):
            q = [v for a, v in res if a[0] == t and a[2] == h]
            d = np.array([v["drive"] for v in q])
            m = np.median(d, axis=0)
            err = [v["path"]["rms_mm"] for v in q if v.get("path")]
            r = [x for v in q for x in v.get("rests", [])]
            print(f"{t:4} hops {h:.0f} ok {sum(v['ok'] for v in q)}/{len(q)} rail {sum(v['rail'] > 0 for v in q)} acc {m[3]:4.0f} bands 0-5 {m[7]:4.0f} 5-8 {m[9]:4.0f} 8-15 {m[10]:4.0f} 15-40 {m[11]:4.0f} >30deg/s {100*d[:,5].mean():4.1f}% err {np.median(err) if err else float('nan'):4.1f}"
                  + (f" sway {np.median([x['sway'] for x in r]):.2f} rate {np.median([x['rate'] for x in r]):.1f} off {np.median([x['late_mm'] or 0 for x in r]):.1f}" if r else ""))
    print("%.0f s" % (time.time() - t0))
