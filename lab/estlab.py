"""Filters on the same tapes of the quick ball, beside the truth. lab/estlab.py record | compare"""
import math, pickle, sys
from pathlib import Path
sys.path.insert(0, "lab"); sys.path.insert(0, ".")
import numpy as np, fast
from ballsim import params
HERE = Path(__file__).parent
TAPES = HERE / "tapes.pkl"
EVERY = 8


def main_kf(tape):
    from control.estimator import BallKF
    est, rows = BallKF(fast.B.k), []
    for i, (t, a, frames, s, g) in enumerate(tape):
        est.predict(t, a)
        for f in frames:
            est.correct(*f)
        if i % EVERY == 0:
            st = est.state()
            rows.append([*st["pos"], *st["vel"], *st["bias"]] if st["ok"] else [np.nan] * 6)
    return np.array(rows)


def pack(tape):
    T, A = np.array([r[0] for r in tape]), np.array([r[1] for r in tape])
    F = [(f[0], *f[1], i) for i, r in enumerate(tape) for f in r[2]]
    F = np.array(F)
    truth = np.array([[*r[3], *r[4]] for r in tape])
    return dict(T=T, A=A, FT=F[:, 0].copy(), FZ=F[:, 1:3].copy(), FI=F[:, 3].astype(np.int64), truth=truth[::EVERY])


def record(laws=("main", "b,k|main"), tests=("G1", "H1", "F1"), seeds=range(3), truths=("tennis", "rand")):
    out = []
    for d in pickle.load(open(TAPES, "rb")):
        d["ball"] = d.pop("truth")
        tape = d.pop("tape")
        out.append(d | pack(tape) | dict(main=main_kf(tape)))
    pickle.dump(out, open(HERE / "tapes_small.pkl", "wb"))


BINS = ((0, 2), (2, 20), (20, 60), (60, 150), (150, 1e9))


def score(name, est, tapes, near=None):
    """Median mm off, rms mm/s off, and the pull's error (median/p90; the drag where the filter puts it into the pull) by the ball's speed."""
    out = []
    for tr in dict.fromkeys(d["ball"] for d in tapes):
        acc = [[] for _ in BINS]
        for d in tapes:
            if d["ball"] != tr:
                continue
            r, q = est(d), d["truth"]
            t = d["T"][::EVERY]
            w0 = (t > 2.0) & np.isfinite(r[:, 0])
            v = np.hypot(q[:, 2], q[:, 3])
            e = np.column_stack([np.hypot(*(r[:, 0:2] - q[:, 0:2]).T), np.hypot(*(r[:, 2:4] - q[:, 2:4]).T), np.hypot(*(r[:, 4:6] - q[:, 4:6]).T)])
            for i, (lo, hi) in enumerate(BINS):
                acc[i].append(e[w0 & (v >= lo) & (v < hi)])
        for a in acc:
            x = np.concatenate(a)
            out.append(f"{np.median(x[:,0]):4.1f} {np.sqrt((x[:,1]**2).mean()):4.0f} {np.median(x[:,2]):4.0f}/{np.percentile(x[:,2],90):4.0f}" if len(x) > 20 else " " * 19)
    print(f"{name:34.34s} " + " | ".join(out), flush=True)


def roll_est(**o):
    import roll
    S = roll.spec(**o)
    def f(d):
        out = np.empty((len(d["truth"]), roll.N + 1))
        roll.fly(d["T"], d["A"], d["FT"], d["FZ"], d["FI"], S, EVERY, out)
        return out
    return f


def load():
    return pickle.load(open(HERE / "tapes_small.pkl", "rb"))


if __name__ == "__main__":
    record()
