import time; from loop import *
r = Run("tennis1", 1, at=(60.0, 0.0)); T = {"filter, ticks": [], "filter, frames": [], "state": [], "law": []}
def timed(f, n):
    def g(*a, **k):
        t = time.perf_counter_ns(); x = f(*a, **k); T[n].append(time.perf_counter_ns() - t); return x
    return g
k = r.kf; k.predict, k.correct, k.state = timed(k.predict, "filter, ticks"), timed(k.correct, "filter, frames"), timed(k.state, "state")
l = r.law; r.law = type("L", (), {"__call__": lambda s, *a: go(*a), "__getattr__": lambda s, n: getattr(l, n)})(); go = timed(l.__call__, "law")
r.run(20.0)
print("new " if NEW else "main", "; ".join(f"{n} {np.median(v)/1e3:.0f} us (p99 {np.percentile(v, 99)/1e3:.0f}, worst {max(v[50:])/1e3:.0f})" for n, v in T.items()), f"| {sum(sum(v) for v in T.values())/20e9*100:.2f} % of a core")
