"""Frames that do not show the ball, about one time a second, while its target jumps every 0.9 s; and balls hit where they lie. Per run rail and farthest off the target, to be paired by seed. odds.py OUT.json"""
import sys; OUT = sys.argv[1]; import json; import cases as c; from loop import *; from more import hit; from concurrent.futures import ProcessPoolExecutor
B = [f"tennis{i}" for i in range(8)] * 16 + ["golf", "pingpong"] * 16 + [f"rand{i}" for i in range(60)] * 2
def bad(run, mm, drift):
    """`run` frames in a row at a place mm off the ball (then they stay there, or go on by `drift` mm a frame), once a second at a random frame"""
    def f(b, i):
        r = Run(b, i, at=(60.0, 0.0)); g = np.random.default_rng([i, 21]); st = {}
        def see(t, xy, n):
            if t < 1: return [(t, xy)]
            if "p" not in st and g.random() < 1 / 124:
                a, d = g.uniform(0, 2 * math.pi, 2); st.update(p=np.array(xy) + mm * np.array([math.cos(a), math.sin(a)]), d=drift * np.array([math.cos(d), math.sin(d)]), n=run)
            if "p" not in st: return [(t, xy)]
            p = st["p"] + g.normal(0, .15, 2); st["p"] = st["p"] + st["d"]; st["n"] -= 1
            if st["n"] == 0: st.clear()
            return [(t, p)]
        r.see = see; far = []
        for k in range(8):
            r.run(0.9); to = g.uniform(-60, 60, 2); r.law.set_target(to)
        r.run(3.0); q = r.a(); m = q[:, 0] > r.t - 1.0
        return r.rails, float(np.hypot(q[m, 1] - to[0], q[m, 2] - to[1]).max())
    return f
C = {"one 30 mm off": bad(1, 30, 0), "two in a row, 30 mm off, at one place": bad(2, 30, 0), "two in a row, 30 mm off, 4 mm a frame": bad(2, 30, 4), "two in a row, 10 mm off, 4 mm a frame": bad(2, 10, 4), "three in a row, 30 mm off, at one place": bad(3, 30, 0), "hit at 200, lies": hit(200, True), "hit at 300, lies": hit(300, True), "hit at 350, lies": hit(350, True)}
def one(a): n, k = a; r, far = C[n](B[k], 5000 + k); return r > 0, round(far, 1)
if __name__ == "__main__":
    d = {}
    with ProcessPoolExecutor() as p:
        for v in C:
            x = d[v] = list(p.map(one, [(v, k) for k in range(len(B))], chunksize=4)); n = lambda i, j: f"{sum(q[0] for q in x[i:j])}/{j - i} (far median {np.median([q[1] for q in x[i:j]]):.1f}, worst {max(q[1] for q in x[i:j]):.0f})"
            print(f"{v}: tennis {n(0, 128)} | golfpp {n(128, 160)} | rand {n(160, 280)}", flush=True)
    json.dump(d, open(OUT, "w"))
