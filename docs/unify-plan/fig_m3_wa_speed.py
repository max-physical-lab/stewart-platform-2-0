"""M3 W-A analysis (scratch): see docs/unify-plan/16-motion-control.md §5 for the definitions and the reading."""
import glob, json, os, sys
import numpy as np
from scipy.signal import savgol_filter
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

D, FIG, JSON_OUT = sys.argv[1], sys.argv[2], sys.argv[3]
runs = []
for f in sorted(glob.glob(os.path.join(D, "run-*.jsonl"))):
    rows = [json.loads(l) for l in open(f)]
    h = next(r for r in rows if r.get("kind") == "header")
    tk = [r for r in rows if r.get("kind") == "tick" and "theta_read" in r]
    t = np.array([r["t"] for r in tk]); c = np.array([r["theta_cmd"] for r in tk]); a = np.array([r["theta_read"] for r in tk])
    dur, th0, to = float(h["dur"]), np.array(h["th0"], float), np.array(h["to"], float)
    P = float(np.pi * np.abs(to - th0).max() / dur)
    mv = [i for i in range(6) if np.ptp(c[:, i]) > 5]
    tg = np.arange(t[0], t[-1], 1 / 800.0)
    cg = np.stack([np.interp(tg, t, c[:, i]) for i in range(6)], 1)
    ag = np.stack([np.interp(tg, t, a[:, i]) for i in range(6)], 1)
    cmd_peak = float(np.abs(savgol_filter(cg, 33, 2, deriv=1, delta=1 / 800.0, axis=0))[:, mv].max())
    real = np.abs(savgol_filter(ag, 49, 2, deriv=1, delta=1 / 800.0, axis=0))[:, mv]
    real_p99 = float(np.percentile(real.max(1), 99))
    raw = max(float(np.abs(a[:, i] - c[:, i]).max()) for i in mv)
    lag_err = []
    for i in mv:
        lag_err.append(min(np.abs(a[:, i] - np.interp(t - d / 1e3, t, c[:, i])).max() for d in np.arange(0, 60.5, 0.5)))
    stat = next(r for r in rows if r.get("kind") == "stat")
    runs.append(dict(run=os.path.basename(f)[4:-6], speed=int(round(P / 50.0) * 50), dur=dur, planned=P, cmd_peak=cmd_peak,
                     reached=cmd_peak >= 0.95 * P, real_p99=real_p99, ratio=real_p99 / P, raw_max=raw, lag_max=float(max(lag_err)),
                     stat_peak=stat.get("peak"), stat_max=stat.get("max")))
json.dump(runs, open(JSON_OUT, "w"), indent=1)
print(f"{'run':>17} {'spd':>4} {'dur':>6} {'plan':>6} {'cmd':>6} {'rch':>4} {'real':>6} {'r/p':>5} {'raw':>5} {'lag':>5} {'stat.pk':>8} {'stat.max':>8}")
for r in runs:
    print(f"{r['run']:>17} {r['speed']:>4} {r['dur']:6.3f} {r['planned']:6.1f} {r['cmd_peak']:6.1f} {('y' if r['reached'] else 'n'):>4} {r['real_p99']:6.1f} {r['ratio']:5.2f} {r['raw_max']:5.2f} {r['lag_max']:5.2f} {r['stat_peak']:8.1f} {r['stat_max']:8.2f}")
for s in (150, 200):
    g = [r for r in runs if r["speed"] == s and r["reached"]]
    n = [r for r in runs if r["speed"] == s and not r["reached"]]
    print(f"speed {s}: reached {len(g)} not {len(n)}; ratio median {np.median([r['ratio'] for r in g]):.3f} "
          f"p-range {min(r['ratio'] for r in g):.3f}-{max(r['ratio'] for r in g):.3f}; realised p99 median {np.median([r['real_p99'] for r in g]):.1f}; "
          f"lag-err median {np.median([r['lag_max'] for r in g]):.3f} max {max(r['lag_max'] for r in g):.3f}; raw median {np.median([r['raw_max'] for r in g]):.3f}")
fig, ax = plt.subplots(1, 2, figsize=(10, 4.2))
for s, col in ((150, "tab:blue"), (200, "tab:red")):
    for r in runs:
        if r["speed"] != s: continue
        mk = "o" if r["reached"] else "x"
        ax[0].scatter(r["planned"], r["ratio"], color=col, marker=mk, s=28)
        ax[1].scatter(r["real_p99"], r["lag_max"], color=col, marker=mk, s=28)
        ax[1].scatter(r["real_p99"], r["raw_max"], color=col, marker=mk, s=18, alpha=0.3)
ax[0].axhline(1.0, color="k", lw=0.8, ls="--")
ax[0].set(xlabel="planned peak, deg/s (π·A/dur, largest leg)", ylabel="realised p99 ÷ planned", title="speed: realised vs planned",
          ylim=(0.4, 1.3))
ax[1].set(xlabel="realised p99 peak, deg/s", ylabel="max error over moving legs, deg", title="error vs realised peak (dark: lag-aligned; light: raw)")
ax[1].axvline(250, color="gray", lw=0.8, ls=":")
fig.suptitle("W-A: legsd roundtrips at 150 and 200 deg/s (blue 150, red 200; × = commanded peak short of plan, EASE)", fontsize=9)
fig.tight_layout()
fig.savefig(FIG, dpi=130)
print("fig", FIG)
