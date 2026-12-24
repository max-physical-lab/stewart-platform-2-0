"""LAB. The plate at rest under a tennis ball: how the loop's delay and the corner go together. R of tilt.py with the camera latency fixed.  python lab/osc.py LAWS SEEDS -o FILE"""
import json, sys
from multiprocessing import get_context
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import tilt

D0 = tilt.draw


def one(job):
    law, lat, seed = job
    tilt.draw = lambda s: (D0(s)[0], lat, D0(s)[2])
    r, rows, b = tilt.fly(law, "R", seed, "tennis", True)
    rows = rows[rows[:, 0] > b + 3]
    if len(rows) < 800:
        return {"law": law, "lat": lat, "seed": seed}
    x = rows[:, 7:9] - rows[:, 7:9].mean(0)
    P = (np.abs(np.fft.rfft(x * np.hanning(len(x))[:, None], axis=0)) ** 2).sum(1)
    f = np.fft.rfftfreq(len(x), 1 / 800)
    return {"law": law, "lat": lat, "seed": seed, "hz": float(f[1:][P[1:].argmax()]), **r["rest"]}


if __name__ == "__main__":
    laws, n = sys.argv[1].split(";"), int(sys.argv[2])
    jobs = [(q, l, s) for q in laws for l in (.015, .025, .035, .05) for s in range(n)]
    with get_context("spawn").Pool(4) as p, open(sys.argv[4], "w") as out:
        for r in p.imap(one, jobs, 1):
            print(json.dumps(r), file=out, flush=True)
