"""Run a design study from its spec (design/method/spec.py; design/run.mjs, ported):
  uv run python -m design.run design/studies/plate-e5.json [--workers n]
-> design/out/studies/<name>-<hash>/ result.json (decision, screen and
certify tables, certificate, wall times), log.jsonl (every evaluation),
spec.json (the normalized spec the hash is of; the same hash as the JS's).
Evaluations are cached across studies (design/method/cache.py): a rerun only
computes what is new. The tables printed are design/method/report.py's.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import resource
import time
from pathlib import Path

from space.jsjson import fixed

from .method import worker
from .method.cache import Cache
from .method.decide import decide
from .method.evaluator import Evaluator
from .method.funnel import Funnel
from .method.jsonout import stringify
from .method.pool import Pool, default_size
from .method.report import report
from .method.search import Search
from .method.spec import load_spec

ROOT = Path(__file__).resolve().parent.parent
SHOWN = {"boundary", "certified", "nonmonotone", "screen-fill", "calibrated", "proxy-move", "certify-polls"}


def _cpu() -> float:
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


async def study(file: str, workers: int | None) -> tuple[dict, Path]:
    t0, cpu0 = time.perf_counter(), _cpu()
    rig = json.loads((ROOT / "web" / "assets" / "rig.json").read_text())
    from .ops import built_params  # noqa: PLC0415
    built = built_params(rig)
    spec, h = load_spec(file, built)
    out_dir = ROOT / "design" / "out" / "studies" / f"{spec['name']}-{h}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "spec.json").write_text(stringify(spec, 1))
    log_file = (out_dir / "log.jsonl").open("w")

    def log(x):
        el = time.perf_counter() - t0
        log_file.write(stringify({"t": round(1e3 * el), **x}) + "\n")
        log_file.flush()
        if x["ev"] in SHOWN and (x["ev"] != "boundary" or x.get("level") != "proxy"):
            print(f"{fixed(el, 1):>6} s  {stringify(x)}", flush=True)
    cache = Cache()
    n = workers or spec["run"]["workers"] or default_size()
    print(f"study {spec['name']}-{h}: {n} workers, cache {cache.fp} ({cache.size()} entries)", flush=True)
    pool = Pool(n, worker.run, worker.init)
    try:
        await pool.ready()  # the workers' init (the built twin, its mass model) is setup
        t_ready = time.perf_counter()
        ev = Evaluator(pool, cache, spec, built, len(rig["legs"]), log)
        baseline = built if spec["objective"]["baseline"] == "built" else spec["objective"]["baseline"]
        if spec["search"]["strategy"] == "funnel":
            res = await Funnel(ev, spec, log).run(baseline)
        else:
            res = await decide(ev, Search(ev, spec, log), spec, baseline, log)
        ms = res.pop("ms")
        total = round(1e3 * (time.perf_counter() - t0))
    finally:
        pool.close()  # the workers exit and are reaped: their CPU is the children's now
        log_file.close()
    out = {"name": spec["name"], "hash": h, "fingerprint": cache.fp, "workers": n, **res,
           "wall": {"setup": round(1e3 * (t_ready - t0)), **ms, "total": total},
           # CPU of the process and its workers; busy = summed task time in the workers
           "cpuMs": round(1e3 * (_cpu() - cpu0)), "busyMs": round(pool.busy_ms())}
    (out_dir / "result.json").write_text(stringify(out, 1))
    return out, out_dir


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="design.run")
    ap.add_argument("spec")
    ap.add_argument("--workers", type=int)
    a = ap.parse_args(argv)
    if a.workers is not None and a.workers < 1:
        ap.error("--workers: a positive integer")

    async def go():
        asyncio.get_running_loop().set_task_factory(asyncio.eager_task_factory)  # as JS async functions
        return await study(a.spec, a.workers)
    out, out_dir = asyncio.run(go())
    spec = json.loads((out_dir / "spec.json").read_text())
    report(out, spec, out_dir / "result.json")


if __name__ == "__main__":
    main()
