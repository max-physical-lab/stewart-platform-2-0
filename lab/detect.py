"""How late the filter says a held ball rolls, and how often it says so of one that does not."""
import sys
sys.path.insert(0, "lab")
import numpy as np, fast
law, test, seeds, truth = sys.argv[1:5]
lo, hi = map(int, seeds.split("-"))
late, disp, false, held_s, v_at = [], [], 0, 0.0, []
for s in range(lo, hi + 1):
    v, r, t0 = fast.fly(law, test, s, truth, keep=True)
    t, x, vel, h, a = r[:, 0], r[:, 1:3], np.hypot(r[:, 3], r[:, 4]), r[:, 15] > 0.5, np.hypot(r[:, 5], r[:, 6])
    held_s += h.sum() * 0.005
    for i in np.flatnonzero(h[:-1] & ~h[1:]):
        j = i
        while j > 0 and h[j]: j -= 1
        d = np.hypot(*(x[j:i + 1] - x[i]).T)  # to here from before
        if vel[i] < 10: false += 1; continue
        k = i
        while k > j and vel[k] > 3: k -= 1
        late.append(t[i] - t[k]); v_at.append(vel[i]); disp.append(np.hypot(*(x[i] - x[k])))
print(f"{law}: rolls {len(late)}, late ms p50/p90 {1e3*np.median(late):.0f}/{1e3*np.percentile(late,90):.0f}, v then {np.median(v_at):.0f}/{np.percentile(v_at,90):.0f}, mm {np.median(disp):.1f}/{np.percentile(disp,90):.1f}; false {false} in {held_s:.0f} s held")
