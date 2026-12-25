"""carry5's `stops` at 70 and 80 mm, many runs, the ball only lay before."""
import sys; from loop import *; import carry5x as c5
for d in (70, 80):
    s = []
    for n, balls in (("tennis", [f"tennis{i}" for i in range(8)] * 40), ("golfpp", ["golf", "pingpong"] * 80), ("rand", [f"rand{i}" for i in range(24)] * 10)):
        rr = [c5.go(b, 1000 + i, d, "stops", False) for i, b in enumerate(balls)]; p = [x[1] for x in rr]
        s.append(f"{n}: rail {sum(x[0] for x in rr)}/{len(rr)} p90 {np.percentile(p, 90):.0f} p99 {np.percentile(p, 99):.0f}")
    print(f"{'new ' if NEW else 'main'} stops at {d}: " + " | ".join(s), flush=True)
