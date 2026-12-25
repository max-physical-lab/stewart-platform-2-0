"""Balls of little drag at points: python lab/slowd.py "TEST[,TEST]" KNOW [-n SEEDS] [--drag D] → points missed by kind. KNOW: `-`, or what the law is told as it is (lab/fast.py fly)"""
import argparse, collections, itertools, math, os, sys
from pathlib import Path
from multiprocessing import Pool
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["OLD_MACHINE"] = os.environ["OLD_BALL"] = "1"
import fast
R = 33.35e-3
def one(a):
    know, test, drag, brk, rel, seed = a
    spec = f"tennis:roll={R*math.tan(math.radians(drag)):.3e},roll_s={R*math.tan(math.radians(brk)):.3e},relief={math.tan(math.radians(rel)):.4f}"
    v = fast.fly(("" if know == "-" else know + "|") + "main", test, seed, spec, level=(1.0, 0.0))
    return a, v
if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("tests"); p.add_argument("know"); p.add_argument("-n", type=int, default=6); p.add_argument("--drag", type=float, default=0.5); p.add_argument("-j", type=int, default=4); p.add_argument("--label", default="")
    a = p.parse_args()
    todo = [(a.know, t, a.drag, b, r, s) for t in a.tests.split(",") for b, r, s in itertools.product((1.5, 2.7, 4.0), (0.4, 0.9, 1.6), range(30, 30 + a.n))]
    with Pool(a.j) as pool: out = pool.map(one, todo, chunksize=2)
    k = collections.Counter(q[0] for _, v in out for q in v["points"]); ok = sum(v["ok"] for _, v in out); rail = sum(v["rail"]["contacts"] > 0 for _, v in out)
    rest = sorted(q[1] for _, v in out for q in v["rest"]); by = {r: sum(not v["ok"] for q, v in out if q[4] == r) for r in (0.4, 0.9, 1.6)}
    print(f"{a.label or a.know:16} {a.tests} drag {a.drag}: {ok}/{len(out)} rail {rail} points missed {sum(k.values())-k['ok']}/{sum(k.values())} {dict(k)} failed by relief {by} rest p50 {rest[len(rest)//2]:.1f} p90 {rest[int(len(rest)*.9)]:.1f}", flush=True)
