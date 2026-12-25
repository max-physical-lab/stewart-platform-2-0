"""hopcost.py: what frames that do not show the ball cost: the camera as REAL's hops, and one wrong frame a second; plate sway at rest, ball off its target, rail"""
import sys, os, math, json; sys.path[:0] = [os.environ.get("HR", os.path.dirname(os.path.abspath(__file__)))]
sys.argv = sys.argv[:1]
import loop; from loop import *; from hops import Hops
from concurrent.futures import ProcessPoolExecutor
L = 6327.0 * math.sin(math.radians(2.1))
def wrong(i, rate, d, run, scale):
    g, st, h = np.random.default_rng([i, 77]), {}, Hops(i, scale=scale)
    def see(t, xy, n):
        xy = h(xy)
        if "n" not in st and g.random() < rate / 124:
            a = g.uniform(0, 2 * math.pi); st.update(n=run, o=(d if d else g.uniform(1.0, 1.3)) * np.array([math.cos(a), math.sin(a)]))
        if "n" in st:
            o = st["o"]; st["n"] -= 1
            if st["n"] == 0: st.clear()
            return [(t, xy + o)]
        return [(t, xy)]
    return see
def bunched(i, right=False):
    """(`right`: said when they were taken, but as late) #1999 as one recording has it: of 8 frames in 64 ms the first is said to have been taken 38 ms later than it was, one of the next four 2 ms after that, and
    the last three come in time; in one round of seven one of the last two is missing"""
    h, g, st = Hops(i), np.random.default_rng([i, 78]), {}
    def see(t, xy, n):
        j, p = n % 8, h(xy)
        if j == 0: st.update(p=[p], t=[t], k=g.integers(1, 5), miss=g.integers(6, 8) if g.random() < 1 / 7 else 0); return []
        if not st: return [(t, p)]
        if j < 5:
            if j == st["k"]: st["p"].append(p); st["t"].append(t)
            return []
        if j == 5 and right: return [*zip(st['t'], st['p']), (t, p)]
        if j == 5: return [(t - 0.0023, st["p"][0]), (t - 0.0002, st["p"][1]), (t + 0.0008, p)]
        return [] if j == st["miss"] else [(t, p)]
    return see
def some(i, lost):
    """an even stream of which a share of the frames does not come (1/2: each other one)"""
    h, g = Hops(i), np.random.default_rng([i, 79])
    return lambda t, xy, n: [] if (n % 2 if lost == 0.5 else g.random() < lost) else [(t, h(xy))]
C = {"hops": (0, 0, 1, 1.0), "hops x2": (0, 0, 1, 2.0), "hops + one 3 mm off": (1, 3, 1, 1.0), "hops + one 8 mm off": (1, 8, 1, 1.0), "hops + one 14 mm off": (1, 14, 1, 1.0), "hops + two 8 mm off": (1, 8, 2, 1.0), "hops + one 1.0-1.3": (1, 0, 1, 1.0), "hops + two 1.0-1.3": (1, 0, 2, 1.0), "bunched": bunched, "bunched at right times": lambda i: bunched(i, True), "lost 10 %": lambda i: some(i, .1), "lost 30 %": lambda i: some(i, .3), "each other": lambda i: some(i, .5)}
if "CASES" in os.environ: C = {k: C[k] for k in os.environ["CASES"].split(",")}
B = [f"tennis{i}" for i in range(8)] * 3 + ["golf", "pingpong"] * 4 + [f"rand{i}" for i in range(32)]
def one(a):
    c, i = a; b, i = B[i], i + int(os.environ.get("OFF", "0")); g = np.random.default_rng([i, 21]); u = g.uniform(0, 2 * math.pi)
    r = Run(b, i, at=(60.0, 0.0), noise=0.0, lean=(L * math.cos(u), L * math.sin(u))); r.see = C[c](i) if callable(C[c]) else wrong(i, *C[c]); w = []
    for k in range(8):
        to = g.uniform(-60, 60, 2); r.law.set_target(to); r.run(1.5); q = r.a(); m = q[:, 0] > r.t - .25; w.append(np.hypot(q[m, 1] - to[0], q[m, 2] - to[1]).max())
    r.law.set_target([60, 0]); r.run(9.0); q = r.a(); m = q[:, 0] > r.t - 6; p = q[m, 7:9]
    return r.rails > 0, float(np.median(w)), float(max(w)), float(np.hypot(q[m, 1] - 60, q[m, 2]).max()), float(np.degrees(np.sqrt(((p - p.mean(0)) ** 2).sum(1).mean()) * 1.55 / G)), float(np.degrees(np.ptp(p, axis=0).max() * 1.55 / G))
if __name__ == "__main__":
    with ProcessPoolExecutor(int(os.environ.get("J", "3"))) as p:
        for c in C:
            x = np.array(list(p.map(one, [(c, i) for i in range(len(B))], chunksize=4)), float)
            if "RAW" in os.environ: open(os.environ["RAW"], "a").write(json.dumps([c, os.environ.get("OFF", "0"), x.tolist()]) + "\n")
            for n, lo, hi in (("tennis", 0, 24), ("golfpp", 24, 32), ("rand", 32, 64)):
                y = x[lo:hi]; print(f"{c:22s} {n:7s} rail {int(y[:,0].sum())}/{hi-lo}  1.5 s after a target med {np.median(y[:,1]):4.1f} worst {y[:,2].max():5.1f}  rest off med {np.median(y[:,3]):4.1f} worst {y[:,3].max():5.1f}  plate rms med {np.median(y[:,4]):.3f} worst {y[:,4].max():.3f}  ptp med {np.median(y[:,5]):.2f} worst {y[:,5].max():.2f}", flush=True)
