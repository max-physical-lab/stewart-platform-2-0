"""The side cases whose few runs left a rail contact more than main open, with many more: hit on its way, 1 s of a host or a camera gone, laid far out on a leaning base."""
import sys; import cases as c; from loop import *; from more import hit; from concurrent.futures import ProcessPoolExecutor
B = [f"tennis{i}" for i in range(8)] * 8 + ["golf", "pingpong"] * 8 + [f"rand{i}" for i in range(60)] * 2
def far75(b, i):
    r = Run(b, i, at=(75.0, 0.0), lean=(G * math.sin(math.radians(3)) / 1.55, 0.0)); r.law.set_target([100, 0]); r.run(6.0); return r.rails, 0
CASES = {"hit at 150, on its way": hit(150, False), "hit at 300, on its way": hit(300, False), "hit at 300, lies": hit(300, True), "host stands 1 s": c.stall1, "camera blind 1 s": c.loss1, "laid at 75, target 100, leans 3": far75}
def one(a): n, k = a; return CASES[n](B[k], 700 + k)[0] > 0
if __name__ == "__main__":
    with ProcessPoolExecutor() as p:
        for n in CASES:
            x = list(p.map(one, [(n, k) for k in range(len(B))], chunksize=5)); print(f"{'new ' if NEW else 'main'} {n:32s} rail runs: tennis {sum(x[:64])}/64 | golfpp {sum(x[64:80])}/16 | rand {sum(x[80:])}/120", flush=True)
