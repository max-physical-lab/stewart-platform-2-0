"""Those of `cases` that the rule for a hand might touch, with more seeds; the first second and a half after the start is not looked at."""
import sys; ONLY = sys.argv[1:]; import cases as c; from loop import *; from more import hit

c.BALL = [f"tennis{i}" for i in range(8)] + ["golf", "pingpong"] + [f"rand{i}" for i in range(24)]
def case(name, f):
    if ONLY and not any(o in name for o in ONLY): return
    B = [f"tennis{i}" for i in range(8)] * 5 + ["golf", "pingpong"] * 8 + [f"rand{i}" for i in range(24)] * 2; rows = [f(b, 100 + i) for i, b in enumerate(B)]
    print(f"{'new ' if NEW else 'main'} {name:26s} " + " | ".join(f"{n}: rail {sum(r[0] > 0 for r in rr)}/{len(rr)} med {np.median([r[1] for r in rr]):5.1f} p90 {np.percentile([r[1] for r in rr], 90):5.1f} worst {max(r[1] for r in rr):5.1f}" for n, rr in (("tennis", rows[:40]), ("golf/pp", rows[40:56]), ("rand", rows[56:]))), flush=True)
def leans(deg):
    def f(b, i):
        g = np.random.default_rng([i, 61]); u, w = g.uniform(0, 2 * math.pi, 2); l = 6327.0 * math.sin(math.radians(deg)); r = Run(b, i, at=(50 * math.cos(w), 50 * math.sin(w)), lean=(l * math.cos(u), l * math.sin(u))).run(8.0); return r.rails, c.far(r.a(), 4, 8)
    return f
def hitby(v):
    def f(b, i):
        g = np.random.default_rng([i, 62]); w = g.uniform(0, 2 * math.pi); r = Run(b, i).run(3.0); r.x[2:4] = v * math.cos(w), v * math.sin(w); r.x[16] = 0; r.run(5.0); return r.rails, c.far(r.a(), 3, 8)
    return f
case("stall 0.3 s each second", c.stall); case("lean 2.1", leans(2.1)); case("lean 3", leans(3)); case("lean 4", leans(4)); case("hit, 150 mm/s", hitby(150)); case("hit, 300 mm/s", hitby(300))
