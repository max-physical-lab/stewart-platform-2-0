"""M3 speed sweep (W-C: legsd roundtrips, 6 axes × 60/150/200/250 deg/s, dur ≥ 0.5 s; 80 files, the log says which are which).

usage: python fig_m3_speed_sweep.py RUN_DIR LOG_TXT OUT_JSON OUT_PNG

Per run: planned peak π·A/dur (the cosine's peak on the largest leg); commanded peak (33-point Savitzky–Golay, the reach check: the
command itself must reach its plan); realised peak (61 ms Savitzky–Golay derivative of the readback, p99 over time of the worst moving leg);
raw max |cmd−read| over the moving legs (travel > 5°); lag-aligned max over the moving legs (each leg's own best lag, 0–60 ms, 0.5 ms step).
Runs: the log's phase=done runs, minus aborted/stalled ones. A link loss after complete motion data is kept and flagged; a run whose
motion data is incomplete is excluded.
"""
import json, os, re, sys
import numpy as np
from scipy.signal import savgol_filter

D, LOG, OUT, PNG = sys.argv[1:5]

# the log: cell (axis, speed, index), phase, link loss, and the log's own raw=/ownlag= (checked against this script below)
pat = re.compile(r"^(?P<ax>[a-z+\-]+) (?P<spd>\d+) #(?P<k>\d)(?P<retry> retry\d)?:.*?phase=(?P<ph>\w+).*?run-(?P<f>[\d-]+)\.jsonl")
MAP, LOGNUM = {}, {}
for line in open(LOG):
    x = pat.search(line)
    if x:
        MAP[x.group("f")] = dict(axis=x.group("ax"), speed=int(x.group("spd")), k=int(x.group("k")), phase=x.group("ph"),
                                 retry=bool(x.group("retry")), link="link lost" in line)
    mm = re.search(r"run-(\d{8}-\d{6})\.jsonl", line)
    if mm and "raw=" in line and "ownlag=" in line:
        LOGNUM[mm.group(1)] = (float(re.search(r"raw=([\d.]+)", line).group(1)), float(re.search(r"ownlag=([\d.]+)", line).group(1)))

EXCLUDE = {"20261129-180538": "aborted: link lost (roll+60 #1), motion incomplete",
           "20261129-180621": "aborted: real host stall (z+150 #1), data invalid"}

rows = []
for f in sorted(os.listdir(D)):
    name = f[4:-6]
    info = MAP.get(name)
    if info is None:
        continue
    L = [json.loads(l) for l in open(os.path.join(D, f))]
    h = next(r for r in L if r.get("kind") == "header")
    tk = [r for r in L if r.get("kind") == "tick" and "theta_read" in r]
    t = np.array([r["t"] for r in tk]); c = np.array([r["theta_cmd"] for r in tk]); a = np.array([r["theta_read"] for r in tk])
    dur, th0, to = float(h["dur"]), np.array(h["th0"], float), np.array(h["to"], float)
    P = float(np.pi * np.abs(to - th0).max() / dur)
    mv = [i for i in range(6) if np.ptp(c[:, i]) > 5]
    tg = np.arange(t[0], t[-1], 1 / 800.0)
    cg = np.stack([np.interp(tg, t, c[:, i]) for i in range(6)], 1)
    ag = np.stack([np.interp(tg, t, a[:, i]) for i in range(6)], 1)
    cmd_peak = float(np.abs(savgol_filter(cg, 33, 2, deriv=1, delta=1 / 800.0, axis=0))[:, mv].max())
    real = np.abs(savgol_filter(ag, 49, 2, deriv=1, delta=1 / 800.0, axis=0))[:, mv]
    raw = max(float(np.abs(a[:, i] - c[:, i]).max()) for i in mv)
    lag_err = {i: min(np.abs(a[:, i] - np.interp(t - d / 1e3, t, c[:, i])).max() for d in np.arange(0, 60.5, 0.5)) for i in mv}
    complete = bool(t[-1] - t[0] >= dur and np.abs(c[-1, mv] - th0[mv]).max() < 0.5)  # the roundtrip ends at th0
    flag = None
    if info["link"]:
        flag = "link lost after complete motion data" if complete else "link lost, motion incomplete"
    excl = EXCLUDE.get(name) or (None if complete else "motion incomplete")
    rows.append(dict(run=name, axis=info["axis"], speed=info["speed"], k=info["k"], retry=info["retry"], planned=P,
                     cmd_peak=cmd_peak, reached=bool(cmd_peak >= 0.95 * P), real_p99=float(np.percentile(real.max(1), 99)),
                     raw_max=raw, lag_max=float(max(lag_err.values())), lag_legs=[round(lag_err[i], 3) for i in mv],
                     complete=complete, excluded=excl, flag=flag, log=LOGNUM.get(name)))
for r in rows:
    r["ratio"] = r["real_p99"] / r["planned"]
json.dump(rows, open(OUT, "w"), indent=1)

ok = [r for r in rows if r["excluded"] is None]
print(f"{'run':>17} {'ax':>6} {'spd':>4} {'k':>1} {'plan':>6} {'cmd':>6} {'rch':>3} {'real':>6} {'r/p':>5} {'raw':>5} {'lag':>6}  flag/excl")
for r in sorted(rows, key=lambda r: (r["speed"], r["axis"], r["run"])):
    print(f"{r['run']:>17} {r['axis']:>6} {r['speed']:>4} {r['k']:>1}{'R' if r['retry'] else ' '} {r['planned']:6.1f} {r['cmd_peak']:6.1f} "
          f"{'y' if r['reached'] else 'n':>3} {r['real_p99']:6.1f} {r['ratio']:5.3f} {r['raw_max']:5.2f} {r['lag_max']:6.3f}  {r['excluded'] or r['flag'] or ''}")
print(f"valid {len(ok)}, excluded {len(rows) - len(ok)}")
both = [r for r in rows if r["log"] is not None and r["excluded"] is None]
print(f"vs the log's own numbers ({len(both)} runs): raw |Δ| max {max(abs(r['raw_max'] - r['log'][0]) for r in both):.3f}; "
      f"ownlag Δ (mine − log) min {min(r['lag_max'] - r['log'][1] for r in both):+.3f}, max {max(r['lag_max'] - r['log'][1] for r in both):+.3f}, "
      f"mean {np.mean([r['lag_max'] - r['log'][1] for r in both]):+.3f}")

print("\nper speed (valid runs):")
summary = {}
for s in (60, 150, 200, 250):
    g = [r for r in ok if r["speed"] == s]
    rat = [r["ratio"] for r in g]; lag = [r["lag_max"] for r in g]; raw = [r["raw_max"] for r in g]; rp = [r["real_p99"] for r in g]
    summary[s] = dict(n=len(g), ratio_med=float(np.median(rat)), ratio_min=float(min(rat)), ratio_max=float(max(rat)),
                      real_med=float(np.median(rp)), lag_med=float(np.median(lag)), lag_min=float(min(lag)), lag_max=float(max(lag)),
                      raw_med=float(np.median(raw)), raw_min=float(min(raw)), raw_max=float(max(raw)),
                      not_reached=sum(1 for r in g if not r["reached"]))
    s_ = summary[s]
    print(f"  {s:>3}: n {s_['n']:>2}  real/plan med {s_['ratio_med']:.3f} [{s_['ratio_min']:.3f}, {s_['ratio_max']:.3f}]  "
          f"lag-aligned med {s_['lag_med']:.3f} [{s_['lag_min']:.3f}, {s_['lag_max']:.3f}]  raw med {s_['raw_med']:.3f} [{s_['raw_min']:.2f}, {s_['raw_max']:.2f}]")
json.dump(summary, open(OUT.replace(".json", "_summary.json"), "w"), indent=1)

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
fig, ax = plt.subplots(1, 2, figsize=(10.5, 4.4))
col = {60: "tab:green", 150: "tab:blue", 200: "tab:orange", 250: "tab:red"}
for s in (60, 150, 200, 250):
    g = [r for r in ok if r["speed"] == s]
    ax[0].scatter([r["planned"] for r in g], [r["ratio"] for r in g], color=col[s], s=16, label=f"{s}")
    ax[1].scatter([r["real_p99"] for r in g], [r["lag_max"] for r in g], color=col[s], s=18, label=f"{s} lag-aligned")
    ax[1].scatter([r["real_p99"] for r in g], [r["raw_max"] for r in g], color=col[s], s=10, alpha=0.3)
    ax[1].scatter([summary[s]["real_med"]], [summary[s]["lag_med"]], color=col[s], marker="D", s=50, edgecolor="k", zorder=5)
ax[0].axhline(1.0, color="k", lw=0.8, ls="--")
ax[0].set(xlabel="planned peak, deg/s (π·A/dur, largest leg)", ylabel="realised p99 ÷ planned", title="realised tracks plan", ylim=(0.9, 1.15))
ax[0].legend(title="speed (deg/s)", fontsize=8)
ax[1].axvline(250, color="gray", lw=0.8, ls=":")
ax[1].set(xlabel="realised p99 peak, deg/s", ylabel="error over moving legs, deg",
          title="error vs realised peak")
fig.suptitle("W-C: legsd roundtrips at 60/150/200/250 deg/s, 6 axes, valid runs. Right: dark = lag-aligned, light = raw, ◆ = medians", fontsize=9)
fig.tight_layout()
fig.savefig(PNG, dpi=130)
print("fig", PNG)
