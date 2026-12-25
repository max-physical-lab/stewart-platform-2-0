"""Ticks on which the filter says that the ball lies and it goes faster than 10 mm/s: share, the longest run of them, how far it went in it; and the last share of a rolling ball's drag."""
import sys; import cases as c
from loop import *
for noise in (0.15, 0.25, 0.4):
    for grp, balls in (("tennis", [f"tennis{i}" for i in range(8)]), ("golf/pp", ["golf", "pingpong"] * 3), ("rand", [f"rand{i}" for i in range(24)])):
        share, longest, gone, off = [], 0.0, 0.0, []
        for i, b in enumerate(balls):
            r = Run(b, i, at=(60.0, 0.0), noise=noise); g = np.random.default_rng(i)
            for k in range(5): r.run(1.5); r.law.set_target(g.uniform(-60, 60, 2))
            r.law.set_target([0, 0]); r.run(4.0); q = r.a()
            wrong = (q[:,13] > 0) & (np.hypot(q[:,3], q[:,4]) > 10); share.append(wrong.mean())
            s = None
            for k, w in enumerate(np.append(wrong, False)):
                if w and s is None: s = k
                if not w and s is not None:
                    longest = max(longest, q[k-1,0]-q[s,0]); gone = max(gone, math.hypot(q[k-1,1]-q[s,1], q[k-1,2]-q[s,2])); s = None
            e = q[q[:,0] > 10.5]; off.append(np.hypot(e[:,1], e[:,2]).max())
        print(f"sigma {noise} {grp:8s} wrongly lying: mean {100*np.mean(share):.2f} % worst {100*max(share):.2f} %, longest {1e3*longest:.0f} ms, {gone:.1f} mm; off at the end worst {max(off):.1f} median {np.median(off):.1f}", flush=True)
