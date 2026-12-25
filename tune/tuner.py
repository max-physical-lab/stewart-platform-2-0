"""The numbers that matter, tuned together: CMA-ES (Hansen's `cma`) in the logarithm of each number's factor, every generation on balls of its own (so none is learnt by heart), every
candidate of a generation on the same ones. uv run --with cma python tune/tuner.py OUT MINUTES SEED NAME,NAME… [+cut:X…] [-j 4] [--from FILE]
The hand-made set is a candidate of every generation: what is said of the best is said against it."""
import json, math, pickle, shutil, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import cma
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import one, template
from table import values

GROUPS = "goal,fast,push,path,F12,lies,hand,hard"  # (F9 to F11 ask for more than the plate's speed limit: nothing is tuned by them)


def loss(v: dict) -> float:
    """A run's error over what its level allows (1: just passed), 3 at the most; and 10 for a contact with the rail."""
    if v["void"] is not None and not v["rail"]:
        return 3.0
    q = lambda k, x: 3.0 if v.get(k) is None else min(v[k] / x, 3.0)
    e = {"goal": lambda: (q("worst", 10) + q("back", 1.5)) / 2, "push": lambda: (q("worst", 20) + q("back", 1.5)) / 2, "path": lambda: (q("off", 15) + q("worst", 40)) / 2,
         "F12": lambda: (q("off", 15) + q("worst", 40)) / 2, "fast": lambda: max(0.0, (v["out"] or 0) - 100) / 20}.get(v["g"], lambda: (q("off", 10) + q("back", 3)) / 2)()
    return e + 10.0 * bool(v["rail"]) + q("shake", 0.25)


def total(rows: list[dict]) -> tuple[float, int]:
    by = {}
    for v in rows:
        by.setdefault(v["g"], []).append(loss(v))
    return float(np.mean([np.mean(x) for x in by.values()])), sum(bool(v["rail"]) for v in rows)


def main():
    a, j = sys.argv[1:], 4
    if "-j" in a:
        k = a.index("-j"); j = int(a[k + 1]); del a[k : k + 2]
    before = None
    if "--from" in a:
        k = a.index("--from"); before = Path(a[k + 1]); del a[k : k + 2]
    out, minutes, seed, names, cuts = Path(a[0]), float(a[1]), int(a[2]), a[3].split(","), "".join(a[4:])
    out.mkdir(parents=True, exist_ok=True)
    now, t0 = {k: v[0] for k, v in values().items()}, time.time()
    es = pickle.loads(before.read_bytes()) if before else cma.CMAEvolutionStrategy([0.0] * len(names), 0.35, {"seed": seed + 1, "popsize": 11, "verbose": -9, "bounds": [-1.6, 1.6]})
    of, took = template(), 0.0
    text = lambda x: "+".join(f"{n}={now[n] * math.exp(q):.5g}" for n, q in zip(names, x)) + cuts
    with ThreadPoolExecutor(j) as ex, open(out / "gens.jsonl", "a") as log:
        while time.time() - t0 + took < 60 * minutes:
            t1, gen = time.time(), es.countiter
            X, d = es.ask(), out / f"g{gen}"
            d.mkdir(exist_ok=True)
            todo = ["base" + cuts, *map(text, X), text(es.mean)]
            said = list(ex.map(lambda v: one(of, v, "tune", "1", GROUPS, d, lo=100 + 1000 * seed + gen), todo))
            for s in said:
                if "FAILED" in s:
                    print(s, flush=True)
            J = [total([json.loads(q) for q in (d / f"{v.replace(':', '-')}.jsonl").read_text().split("\n") if q]) for v in todo]
            es.tell(X, [q[0] for q in J[1:-1]])
            shutil.rmtree(d)
            log.write(json.dumps(dict(gen=gen, base=J[0], mean=J[-1], best=min(J[1:-1]), sigma=es.sigma, at=text(es.mean), sd=[round(float(q), 3) for q in es.sigma * np.sqrt(np.diag(es.C))])) + "\n"); log.flush()
            (out / "state.pkl").write_bytes(es.pickle_dumps())
            took = time.time() - t1
    shutil.rmtree(of)


if __name__ == "__main__":
    main()
