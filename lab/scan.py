"""LAB. Many balls on the quick simulator (evals/scenarios.py, no hub): python lab/scan.py -o DIR [--tests G1,G2] [--seeds 0-9] NAME=BALLSPEC...
Each run as lab/realkit.py keeps a tape's (DIR/NAME/TEST-SEED.npz), so one ruler reads REAL, the served machine and this. A run's ball lies anew (relief_seed)
and its machine is the REAL one of 12-25: lean, delay and noise drawn from what was measured there."""
import argparse, json, sys, time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np
from evals.scenarios import run
from control import balltests
from hw.ballsample import resolve
from hw.camera import CameraSpec


def one(job):
    out, name, spec, test, seed = job
    rng = np.random.default_rng([seed, 77])
    level = [float(rng.uniform(1.1, 2.1)), float(rng.uniform(-0.9, 0.6))]
    cam = CameraSpec(latency=float(rng.uniform(0.024, 0.026)), noise_px=float(rng.uniform(0.04, 0.15)))
    p = balltests.program(test, seed)
    ball = resolve(f"{spec}{',' if ':' in spec else ':'}relief_seed={seed + 200 * (test == 'G2')}")
    _, log = run({"kind": "test", "program": p, "level": level}, "tennis", camera=cam, seed=seed, truth=ball)
    if (t0 := log["began"]) is None:
        return name, test, seed, "never began"
    b = np.array([(f.t - log["t0"], f.t - log["t0"], *(f.xy if f.xy is not None else (np.nan, np.nan))) for f in log["frames"]], float)
    d = Path(out) / name
    d.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(d / f"{name}-{test}-{seed}.npz", ball=b, plate=np.column_stack([log["t"], log["cmd"][:, 3:5]])[::2], meas=np.column_stack([log["t"], log["pose"][:, 3:5]])[::4],
                        marks=np.array([(t0 + t, x, y) for t, x, y in p.targets], float).reshape(-1, 3), pushes=np.array([t for t, _, _ in log["pushed"]]), t0=t0, end=t0 + p.secs, test=test, seed=seed, law="{}")
    return name, test, seed, "ok"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("balls", nargs="+")
    ap.add_argument("-o", required=True)
    ap.add_argument("--tests", default="G1,G2")
    ap.add_argument("--seeds", default="0-9")
    ap.add_argument("-j", type=int, default=4)
    a = ap.parse_args()
    lo, hi = map(int, a.seeds.split("-"))
    jobs = [(a.o, *b.split("=", 1), t, s) for s in range(lo, hi + 1) for t in a.tests.split(",") for b in a.balls]
    start = time.time()
    with ProcessPoolExecutor(a.j) as ex:
        for r in ex.map(one, jobs):
            print(*r, f"{time.time() - start:.0f}", flush=True)
