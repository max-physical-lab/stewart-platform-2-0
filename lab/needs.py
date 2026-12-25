"""LAB. The tilt a path needs of itself: the ball is carried along it perfectly, and what the plate must lean for that is read off. python lab/needs.py F1,F6 0-9 tennis:relief=0.0203,tennis:relief=0
As lab/tilt.py's `drive` (200 Hz): the tilt's rate rms, its acceleration rms and 99 % (deg/s²), from the end of the path's ramp on, and the same of the path alone (a ball without friction or hollows)."""
import sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import numpy as np
from ballsim import G, params, start, step
from control import balltests
from tilt import D, truth_of

DT, SUB = 1 / 800, 3
GK = D * 180 / np.pi


def carried(test, seed, truth):
    prog = balltests.program(test, seed)
    p = prog.path
    t = np.arange(0.0, prog.secs, DT / SUB)
    r, v, a = p.at(t)
    r, v, a = (np.asarray(q).reshape(len(t), 2) if np.asarray(q).shape[0] == len(t) else np.asarray(q).T for q in (r, v, a))
    P, waves = params(truth_of(truth, seed))
    s = start(*r[0], seed)
    need = np.empty_like(a)
    for i in range(len(t)):
        s[0:2], s[2:4] = r[i], v[i]
        step(s, P, waves, 0.0, 0.0, 0.0, 0.0, DT / SUB, 1)
        need[i] = a[i] - (s[2:4] - v[i]) / (DT / SUB)
    k = t >= p.ramp
    return [np.degrees(np.arcsin(np.clip(q[k][:: 4 * SUB] / GK, -1, 1))) for q in (need, a)]


def nums(x):
    v = np.diff(x, axis=0) * 200
    w = np.hypot(*(np.diff(v, axis=0) * 200).T)
    f = np.fft.rfftfreq(len(v), 1 / 200)
    F = (abs(np.fft.rfft(v, axis=0)) ** 2).sum(1)
    return np.sqrt((v**2).sum(1).mean()), np.sqrt((w**2).mean()), np.percentile(w, 99), np.sqrt(2 * (F * (2 * np.pi * f) ** 2)[f <= 5].sum()) / len(v), np.hypot(*x.T).max()


if __name__ == "__main__":
    lo, _, hi = sys.argv[2].partition("-")
    for test in sys.argv[1].split(","):
        for truth in sys.argv[3].split(","):
            R = [carried(test, s, truth) for s in range(int(lo), int(hi or lo) + 1)]
            a, b = np.array([nums(q[0]) for q in R]), np.array([nums(q[1]) for q in R])
            print(f"{test:4s}{truth:24s} path alone: rate {np.median(b[:,0]):6.2f} acc rms {np.median(b[:,1]):6.1f} | with this ball: rate rms {np.median(a[:,0]):6.1f}  acc rms {np.median(a[:,1]):7.1f} [{a[:,1].min():.0f}, {a[:,1].max():.0f}] p99 {np.median(a[:,2]):7.0f}, of it below 5 Hz {np.median(a[:,3]):6.0f} | most lean {np.median(a[:,4]):.1f} deg", flush=True)
