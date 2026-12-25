"""c7.py N [-] : a hand brings the ball 60, 70, 80 mm out and lets go within 0.4 s of stopping (reader 1's carry7, its seeds), N/2 tennis, N/4 golf and pingpong, N/4 sampled a distance."""
import sys, os
sys.path.insert(0, os.path.join(os.getcwd(), "rev")); sys.path.insert(0, os.getcwd())
from multiprocessing import get_context
def one(a):
    import carry5x as c5
    b, i, d = a; return a, c5.go(b, 1000 + i, d, "stops", False)
if __name__ == "__main__":
    import numpy as np
    N = int(sys.argv[1]); ds = [int(x) for x in (sys.argv[2] if len(sys.argv) > 2 else "60,70,80").split(",")]
    G = dict(tennis=[f"tennis{i}" for i in range(8)] * 40, golfpp=["golf", "pingpong"] * 80, rand=[f"rand{i}" for i in range(24)] * 10)
    n = dict(tennis=N // 2, golfpp=N // 4, rand=N // 4)
    jobs = [(b, i, d) for d in ds for g in G for i, b in enumerate(G[g][: n[g]])]
    with get_context("spawn").Pool(int(os.environ.get("J", 6))) as p: R = p.map(one, jobs, chunksize=4)
    for g in G:
        s = []
        for d in ds:
            q = [r for a, r in R if a[2] == d and a[0] in G[g]]; f = [x[1] for x in q]
            s.append(f"{d}: rail {sum(x[0] for x in q)}/{len(q)} p90 {np.percentile(f, 90):.0f} tilt {np.median([x[2] for x in q]):.0f}")
        print(f"{g:7}" + " | ".join(s), flush=True)
