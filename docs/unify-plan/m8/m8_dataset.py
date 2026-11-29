"""M8 dataset (scratch → docs/unify-plan/fig_m8_*.py): one row per moving leg of each valid run.
Sources: W-A (roundtrips 150/200), W-C (roundtrips 60/150/200/250, the valid runs of wc_runs.json), W-B (single-leg moves, leg i only).
Per leg: v = peak |command rate| (33-pt SG on the 800 Hz grid, deg/s), a = peak |command acceleration| (deg/s², SG deriv 2),
raw = max |read−cmd| over the ticks (deg), lag = the leg's own best delay (ms, 0–60 ms, 0.5 ms step),
res = max |read(t) − cmd(t−lag)| (deg), amp = |to−th0| (deg, the leg's excursion), th0 = the leg's rest (deg), src (W-A/W-B/W-C)."""
import json, os, sys
import numpy as np
from scipy.signal import savgol_filter

S = sys.argv[1]
OUT = sys.argv[2]
wc_runs = {r["run"]: r for r in json.load(open(os.path.join(S, "wc_runs.json")))}
wa_dir, wc_dir, wb_dir = os.path.join(S, "wa"), os.path.join(S, "wc"), os.path.join(S, "wb")
rows = []

def leg_rows(path, src, run):
    L = [json.loads(l) for l in open(path)]
    h = next(r for r in L if r.get("kind") == "header")
    tk = [r for r in L if r.get("kind") == "tick" and "theta_read" in r]
    t = np.array([r["t"] for r in tk]); c = np.array([r["theta_cmd"] for r in tk]); a_ = np.array([r["theta_read"] for r in tk])
    dur, th0, to = float(h["dur"]), np.array(h["th0"], float), np.array(h["to"], float)
    mv = [i for i in range(6) if np.ptp(c[:, i]) > 5]
    tg = np.arange(t[0], t[-1], 1 / 800.0)
    cg = np.stack([np.interp(tg, t, c[:, i]) for i in range(6)], 1)
    out = []
    for i in mv:
        v = float(np.abs(savgol_filter(cg[:, i], 33, 2, deriv=1, delta=1 / 800.0)).max())
        acc = float(np.abs(savgol_filter(cg[:, i], 33, 2, deriv=2, delta=1 / 800.0)).max())
        raw = float(np.abs(a_[:, i] - c[:, i]).max())
        best = min((float(np.abs(a_[:, i] - np.interp(t - d / 1e3, t, c[:, i])).max()), d) for d in np.arange(0, 60.5, 0.5))
        out.append(dict(run=run, src=src, leg=i, v=v, acc=acc, raw=raw, lag=best[1], res=best[0], amp=float(abs(to[i] - th0[i])),
                        th0=float(th0[i]), dur=dur, nmov=len(mv)))
    return out

for f in sorted(os.listdir(wa_dir)):
    rows += leg_rows(os.path.join(wa_dir, f), "W-A", f[4:-6])
for f in sorted(os.listdir(wc_dir)):
    run = f[4:-6]
    if run not in wc_runs or wc_runs[run]["excluded"]:
        continue
    rows += leg_rows(os.path.join(wc_dir, f), "W-C", run)
for f in sorted(os.listdir(wb_dir)):
    run = f[4:-6]
    if run < "20261129-175859" or run > "20261129-180024":
        continue  # the single-leg window (wb also holds W-A/W-C copies)
    L = [json.loads(l) for l in open(os.path.join(wb_dir, f))]
    tk = [r for r in L if r.get("kind") == "tick" and "theta_read" in r]
    c = np.array([r["theta_cmd"] for r in tk])
    if sum(np.ptp(c[:, i]) > 5 for i in range(6)) == 1:
        rows += leg_rows(os.path.join(wb_dir, f), "W-B", run)
json.dump(rows, open(OUT, "w"))
from collections import Counter
print("rows", len(rows), Counter(r["src"] for r in rows), "runs", len({(r["src"], r["run"]) for r in rows}))
print("v range", round(min(r["v"] for r in rows), 1), round(max(r["v"] for r in rows), 1), "acc max", round(max(r["acc"] for r in rows)))
print("W-B rows", sum(1 for r in rows if r["src"] == "W-B"), "amp values", sorted({round(r["amp"]) for r in rows if r["src"] == "W-B"}))
