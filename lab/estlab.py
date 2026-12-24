"""Filters on the same tapes of the quick ball, beside the truth. lab/estlab.py record | score NAME…"""
import pickle, sys
from pathlib import Path
sys.path.insert(0, "lab"); sys.path.insert(0, ".")
import numpy as np, fast
from ballsim import params
TAPES = Path(__file__).parent / "tapes.pkl"


def record(laws=("main", "b,k|main"), tests=("G1", "H1", "F1"), seeds=range(3), truths=("tennis", "rand")):
    out = []
    for tr in truths:
        for l in laws:
            for te in tests:
                for s in seeds:
                    tape = []
                    fast.fly(l, te, s, tr, tape=tape)
                    P, _ = params(*fast.truth_of(tr, s))
                    out.append(dict(law=l, test=te, seed=s, truth=tr, drag=P[3] * fast.G / (1 + P[0]), hold=P[2] * fast.G / (1 + P[0]), tape=tape))
    pickle.dump(out, open(TAPES, "wb"))


def run(new, tape, every=8):
    """[t, true p v pull, est p v pull drag held]"""
    est, rows = new(), []
    for i, (t, a, frames, s, g) in enumerate(tape):
        est.predict(t, a)
        for f in frames:
            est.correct(*f)
        if i % every == 0:
            st = est.state()
            if st["ok"]:
                rows.append((t, *s, *g, *st["pos"], *st["vel"], *st.get("pull", st["bias"]), *st["bias"], st.get("drag", np.nan), st.get("held", np.nan)))
    return np.array(rows)


BINS = ((0, 2), (2, 20), (20, 60), (60, 150), (150, 1e9))


def score(name, new, tapes, show=True):
    acc = {}
    for d in tapes:
        r = run(new, d["tape"])
        r = r[r[:, 0] > 2.0]
        v = np.hypot(r[:, 3], r[:, 4])
        # how long it has been slow: a stop just now, and one of a while ago
        dp = np.hypot(r[:, 7] - r[:, 1], r[:, 8] - r[:, 2]); dv = np.hypot(r[:, 9] - r[:, 3], r[:, 10] - r[:, 4]); dg = np.hypot(r[:, 11] - r[:, 5], r[:, 12] - r[:, 6])
        for tr in (d["truth"],):
            for i, (lo, hi) in enumerate(BINS):
                w = (v >= lo) & (v < hi)
                acc.setdefault((tr, i), []).append(np.column_stack([dp[w], dv[w], dg[w]]))
    out = []
    for tr in dict.fromkeys(d["truth"] for d in tapes):
        for i in range(len(BINS)):
            x = np.concatenate(acc[(tr, i)])
            if len(x):
                out.append(f"{np.median(x[:,0]):4.1f} {np.sqrt((x[:,1]**2).mean()):4.0f} {np.median(x[:,2]):4.0f}/{np.percentile(x[:,2],90):4.0f}")
            else:
                out.append(" " * 19)
    print(f"{name:28.28s} " + " | ".join(out))


if __name__ == "__main__":
    if sys.argv[1] == "record":
        record()
