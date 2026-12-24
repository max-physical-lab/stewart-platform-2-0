"""LAB. What lab/realread.py adds to its row for the comparison of the simulator with the machine: the machine's own delays and noise, and the plate's
and the ball's answer to each order on one time axis.

drive_ms, drive_gain   the encoders against the crank angles sent: the shift and the scale that fit best (least squares, a leg each; the median leg)
cam_ms                 exposure to the host, median; on REAL the τ the tape was written with
noise_mm               a sighting's white noise per axis: third differences while the ball moves slower than 20 mm/s
rests                  for each rest window (as realread's): the plate's mean lean (deg, the way the ball is driven) and the ball's mean place off its target
answers                for each order: the ball's distance, and from -0.1 to 1.5 s in 10 ms steps the lean towards the target (deg) and the way made (mm)"""
import numpy as np
from kin.crank import pose_rotation

AXIS = np.arange(-0.1, 1.5, 0.01)


def drives(run, a, b):
    out = []
    for leg in range(run.sent.shape[1]):
        t, q = run.reads(leg)
        k = (t > a) & (t < b) & np.isfinite(q)
        if k.sum() < 200:
            continue
        best = None
        for d in np.arange(0, 0.0301, 0.0005):
            s = np.interp(t[k] - d, run.tick_t, run.sent[:, leg])
            A = np.column_stack([s, np.ones(k.sum())])
            x, *_ = np.linalg.lstsq(A, q[k], rcond=None)
            e = float(((A @ x - q[k]) ** 2).mean())
            if best is None or e < best[0]:
                best = (e, d, float(x[0]))
        out.append((best[1] * 1e3, best[2], np.degrees(best[0] ** 0.5)))
    m = np.median(np.array(out), 0) if out else [None] * 3
    return {"drive_ms": m[0], "drive_gain": m[1], "drive_rms_deg": m[2]}


def noise(t, x):
    d3 = x[3:] - 3 * x[2:-1] + 3 * x[1:-2] - x[:-3]
    n = len(t) - 6
    v = np.hypot(*(x[6:] - x[:-6]).T) / (t[6:] - t[:-6])
    k = (v < 20) & (t[6:] - t[:-6] < 0.07)
    d = d3[:n][k]
    return None if len(d) < 50 else [float(s) for s in 1.4826 * np.median(np.abs(d - np.median(d, 0)), 0) / 20**0.5]


def timing(read, marks, t0, end, w):
    run = read.run
    ok = np.isfinite(read.xy[:, 0])
    tb, xy = read.t[ok], read.xy[ok]
    tick, sp = np.asarray(run.tick_t, float), np.asarray(run.setpoint, float)
    k4 = np.arange(0, len(tick), 4)
    lean = np.degrees(np.array([pose_rotation(*p)[:2, 2] if np.isfinite(p).all() else (np.nan, np.nan) for p in sp[k4, 3:]]))
    late = np.asarray(run.frame_t, float)[read.keep] - np.asarray(run.frame_truth_t, float)[read.keep]
    out = {**drives(run, t0, end), "cam_ms": float(np.nanmedian(late) * 1e3), "cam_ms_p95": float(np.nanpercentile(late, 95) * 1e3), "noise_mm": noise(tb, xy)}
    goals = [(t0, 0.0, 0.0), *marks]
    out["rests"] = []
    for a, b in w:
        goal = np.array([g[1:3] for g in goals if g[0] <= a + 1e-6][-1])
        i, j = (tick[k4] >= a) & (tick[k4] < b), (tb >= a) & (tb < b)
        if j.sum() > 5:
            out["rests"].append({"lean": np.nanmean(lean[i], 0).tolist(), "off": (xy[j].mean(0) - goal).tolist()})
    out["answers"] = []
    for m in marks:
        at = xy[(tb > m[0] - 0.05) & (tb <= m[0] + 0.005)]
        if not len(at) or m[0] + AXIS[-1] > tick[-1]:
            continue
        d = np.array(m[1:3]) - at.mean(0)
        far = float(np.hypot(*d))
        if far < 15:
            continue
        u = d / far
        g = m[0] + AXIS
        out["answers"].append({"at": round(m[0] - t0, 2), "d": far, "lean": [round(float(x), 3) for x in np.interp(g, tick[k4], lean @ u)], "way": [round(float(x), 2) for x in np.interp(g, tb, (xy - at.mean(0)) @ u)]})
    return out
