"""LAB. One row a recorded ball test: how it went to each point and left it again, and how the plate swayed while the ball had a fixed place to rest.
python lab/realread.py -o FILE TAPE_OR_PATTERN...

Rest: from SETTLE s after the ball was told a point (or was pushed) to the next order. The plate is the setpoint at every tick (800 Hz), its slow drift
over the window taken out. `sway` deg rms, `rate` deg/s rms, `bands` the rate by band, `swing` the share of 1 s pieces over 1 deg rms (the rule of #2009)."""
import argparse, glob, json, sys
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]
import numpy as np
from bench import inputs
from realtime import timing
from bench.ballrun import analyse, read_ball
from host.tapes import tape
from hw.ball import BALLS

SETTLE, BANDS = 1.5, ((0.5, 2), (2, 4), (4, 8), (8, 15), (15, 30))


def windows(test, marks, pushed, t0, t1):
    orders = sorted([m[0] for m in marks] + list(pushed)) or [t0]
    return [(a + SETTLE, b) for a, b in zip([t0, *orders] if test[0] == "H" else orders, [*orders, t1] if test[0] == "H" else [*orders[1:], t1], strict=False) if b - a - SETTLE > 0.9]


def sway(tick, pose, ball, w):
    rows = []
    for a, b in w:
        g = np.arange(a, b, 0.005)
        x = np.column_stack([np.interp(g, tick, pose[:, i]) for i in (3, 4)])
        x = x - np.column_stack([np.polyval(np.polyfit(g - a, x[:, i], 1), g - a) for i in (0, 1)])
        v = np.diff(x, axis=0) / 0.005
        f = np.fft.rfftfreq(len(v), 0.005)
        P = (np.abs(np.fft.rfft(v, axis=0)) ** 2).sum(1) * 2 / len(v) ** 2
        px = (np.abs(np.fft.rfft((x - x.mean(0)) * np.hanning(len(x))[:, None], axis=0)) ** 2).sum(1)
        k = (ball[:, 0] >= a) & (ball[:, 0] < b)
        q = ball[k, 1:]
        rows.append({"s": round(b - a, 2), "sway": float(np.sqrt((x**2).sum(1).mean())), "rate": float(np.sqrt((v**2).sum(1).mean())), "hz": float(np.fft.rfftfreq(len(x), 0.005)[1:][px[1:].argmax()]),
                     "bands": [float(np.sqrt(P[(f >= lo) & (f < hi)].sum())) for lo, hi in BANDS],
                     "swing": float(np.mean([np.sqrt((p - p.mean(0)).__pow__(2).sum(1).mean()) > 1.0 for p in (x[i : i + 200] for i in range(0, len(x) - 150, 200))])),
                     "ball_rms": float(np.sqrt(((q - q.mean(0)) ** 2).sum(1).mean())) if len(q) > 5 else None})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("tape", nargs="+")
    ap.add_argument("-o", required=True, type=Path)
    a = ap.parse_args()
    a.o.parent.mkdir(parents=True, exist_ok=True)
    with a.o.open("w") as out:
        for name in sorted(x for p in a.tape for x in (glob.glob(p) or [p])):
            file, rig, cam = inputs.of(name)
            R = BALLS["tennis"].radius * 1000
            run, data = analyse(str(file), cam, rig, R)
            read = read_ball(str(file), cam, np.asarray(rig["platform"]["center"], float), R)
            kept = tape.run_meta(read.document.header).get("test") or {}
            test, seed = kept["program"]["test"], kept["program"]["seed"]
            t0, end = kept["t0"], read.end if read.end is not None else float(read.t[-1])
            ok = np.isfinite(read.xy[:, 0])
            tb, xy = read.t[ok], read.xy[ok]
            marks = [m for m in read.marks if m[0] >= t0 - 0.05]
            steps = []
            for _i, one in enumerate((run.doc.get("steps") or {}).get("each", [])):
                m = min(marks, key=lambda m: abs(m[0] - read.t[0] - one["t_s"]))
                j = marks.index(m)
                e = marks[j + 1][0] if j + 1 < len(marks) else end
                k = (tb >= m[0]) & (tb < e)
                r = np.hypot(*(xy[k] - np.array(m[1:3])).T)
                since = tb[k] - m[0]
                after = r[since > one["reach_s"]] if one.get("reach_s") is not None else np.zeros(0)
                late = r[since > max(one["reach_s"] or 9, 1.5)] if one.get("reach_s") is not None else np.zeros(0)
                steps.append({"at": round(m[0] - t0, 2), **{x: one.get(x) for x in ("d_mm", "reach_s", "settle_s", "overshoot_mm", "exits", "final_mm")},
                              "left_mm": float(after.max()) if len(after) else None, "left_late_mm": float(late.max()) if len(late) else None})
            pushed = [p[0] for p in data.pushed]
            w = [] if test[0] == "F" else windows(test, marks, pushed, t0, end)
            v = run.doc.get("test") or {}
            more = timing(read, marks, t0, end, w)
            row = {"tape": file.name.split(".")[0], "test": test, "seed": seed, "ok": v.get("ok"), "void": v.get("void"), "said": v.get("said"), "rail": (run.doc.get("rail") or {}).get("contacts"),
                   "law": tape.run_meta(read.document.header).get("law"), "fps": round(len(read.t) / float(read.t[-1] - read.t[0]), 1), "steps": steps, "path": v.get("path"),
                   "rest": sway(np.asarray(read.run.tick_t, float), np.asarray(read.run.setpoint, float), np.column_stack([tb, xy]), w), "pushes": v.get("pushes"), **more}
            out.write(json.dumps(row) + "\n")
            out.flush()
            print(row["tape"], row["ok"], row["said"], flush=True)


if __name__ == "__main__":
    main()
