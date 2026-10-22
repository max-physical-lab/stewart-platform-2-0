"""design.study's workers: spawned processes (coal holds the GIL; coal and
numba state is not fork-safe), each set up once and pulling designs from
one queue, as study.mjs's worker threads. A worker that dies (a crash, the
OOM killer) loses only the design it held, reported as failed; the others
carry on; designs no worker took are reported `not run`. Ctrl-C stops
every worker, and what finished is already streamed. Each worker reports
on its own pipe (a synchronous send: nothing it finished is lost with it).
A second pool, design/method/pool.py (executor, groups, cancel), differs
here: a dead worker there fails every task in flight or queued, and later ones.
"""

from __future__ import annotations

import multiprocessing as mp
import traceback
from multiprocessing.connection import wait
from typing import Any


def _loop(tasks, out, init, run, args) -> None:
    try:
        init(*args)
    except Exception:  # noqa: BLE001 — told to the parent, which runs on without this worker
        out.send(("fail", traceback.format_exc(limit=3)))
        return
    while (job := tasks.get()) is not None:
        n, design = job
        out.send(("start", n))
        out.send(("done", (n, run(design))))


def run_pool(queue: list, workers: int, init, run, args: tuple, report) -> None:
    """run(design) for every design of queue on `workers` processes (each
    init(*args) first) -> report(result) as each arrives."""
    ctx = mp.get_context("spawn")
    tasks = ctx.Queue()
    for job in enumerate(queue):
        tasks.put(job)
    n = min(workers, len(queue))
    for _ in range(n):
        tasks.put(None)
    pipes = [ctx.Pipe(duplex=False) for _ in range(n)]
    procs = [ctx.Process(target=_loop, args=(tasks, w, init, run, args), daemon=True) for _, w in pipes]
    for p in procs:
        p.start()
    for _, w in pipes:
        w.close()  # the child holds its end: EOF on ours when it is gone
    live: dict[Any, int] = {r: k for k, (r, _) in enumerate(pipes)}  # a pipe end -> its worker
    held, seen, why = {}, set(), []  # worker -> the design it holds; designs reported; set-up failures
    try:
        while live:
            for ready in wait(list(live)):
                r: Any = ready  # one of the ends passed in (wait types its result as any waitable)
                w = live[r]
                try:
                    kind, x = r.recv()
                except EOFError:  # the worker is gone
                    del live[r]
                    procs[w].join(5)
                    if w in held:
                        k = held.pop(w)
                        seen.add(k)
                        report({"design": queue[k], "error": f"worker died (exit {procs[w].exitcode})"})
                    continue
                if kind == "fail":
                    why.append(x)
                elif kind == "start":
                    held[w] = x
                else:
                    k, res = x
                    held.pop(w, None)
                    seen.add(k)
                    report(res)
    finally:
        for p in procs:
            if p.is_alive():
                p.terminate()
            p.join(5)
    for k, d in enumerate(queue):
        if k not in seen:
            note = f" ({why[0].strip().splitlines()[-1]})" if why else ""
            report({"design": d, "error": f"not run: every worker died{note}"})
