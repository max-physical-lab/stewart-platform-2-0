"""A ball hit on its way to a target 40 mm off (more.py's `hit`), at several speeds; per run whether it was at the rail and how far off its target it went, to be paired by seed with another law's. hits.py OUT.json"""
import sys; OUT = sys.argv[1]; import json; import cases as c; from loop import *; from more import hit; from concurrent.futures import ProcessPoolExecutor
B = [f"tennis{i}" for i in range(8)] * 32 + ["golf", "pingpong"] * 16 + [f"rand{i}" for i in range(60)] * 4; V = (150, 200, 250, 300, 350)
def one(a): v, k = a; n, far = hit(v, False)(B[k], 3000 + k); return n > 0, round(far, 1)
if __name__ == "__main__":
    d = {}
    with ProcessPoolExecutor() as p:
        for v in V:
            x = d[v] = list(p.map(one, [(v, k) for k in range(len(B))], chunksize=8)); n = lambda i, j: f"{sum(q[0] for q in x[i:j])}/{j - i} (farthest median {np.median([q[1] for q in x[i:j]]):.0f})"
            print(f"{'new ' if NEW else 'main'} hit at {v}, on its way: tennis {n(0, 256)} | golfpp {n(256, 288)} | rand {n(288, 528)}", flush=True)
    json.dump(d, open(OUT, "w"))
