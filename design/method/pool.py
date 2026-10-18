"""Worker pool for evaluation tasks (design/method/pool.mjs, ported; tasks
run in design/method/worker.py, one process each: coal and numba hold the
GIL). Tasks are small (a few rays of one design), so one design spreads over
every worker; there are no rounds. Each task belongs to a group;
cancel(group) drops its queued tasks (they resolve to None) — a design is
known invalid as soon as one ray finds a plate-caused stop. A worker that
dies fails every task in flight or queued, and every later one.

The queue is the pool's, not the executor's: the executor only ever holds
as many tasks as there are workers, so every queued task can be dropped.
"""

from __future__ import annotations

import asyncio
import multiprocessing as mp
import os
from collections import deque
from concurrent.futures import ProcessPoolExecutor


def default_size() -> int:
    return max(1, (os.cpu_count() or 2) - 1)


class Pool:
    def __init__(self, n: int, run, init=None, initargs=()):
        """run(task) -> {ms, …} in a worker process; init(*initargs) once per worker."""
        self.size, self._run = n, run
        self._ex = ProcessPoolExecutor(n, mp_context=mp.get_context("spawn"), initializer=init, initargs=initargs)
        self._queue: deque = deque()
        self._free, self._cancelled, self._busy, self._dead = n, set(), 0.0, None

    async def ready(self) -> int:
        """Every worker started and initialized (the executor starts them on
        demand: a study's setup, as the JS's makePool, waits for them all)."""
        loop, seen = asyncio.get_running_loop(), set()
        while len(seen) < self.size:  # a worker answers only once initialized; a fast one may answer for several
            seen |= set(await asyncio.gather(*(loop.run_in_executor(self._ex, os.getpid) for _ in range(self.size))))
            await asyncio.sleep(0.02)
        return len(seen)

    def busy_ms(self) -> float:
        return self._busy

    def run(self, task: dict, group=None) -> asyncio.Future:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        if self._dead:
            fut.set_exception(self._dead)
        elif group is not None and group in self._cancelled:
            fut.set_result(None)
        else:
            self._queue.append((task, group, fut))
            self._pump()
        return fut

    def _pump(self):
        loop = asyncio.get_running_loop()
        while self._free and self._queue:
            task, group, fut = self._queue.popleft()
            if group is not None and group in self._cancelled:
                fut.set_result(None)
                continue
            self._free -= 1
            loop.run_in_executor(self._ex, self._run, task).add_done_callback(lambda f, out=fut: self._done(f, out))

    def _done(self, f, out):
        self._free += 1
        try:
            m = f.result()
        except Exception as e:  # noqa: BLE001 — a dead worker: every task fails from here on
            self._die(e)
            if not out.done():
                out.set_exception(e)
            return
        self._busy += m.pop("ms", 0)
        if not out.done():
            if "error" in m:
                out.set_exception(RuntimeError(f"task: {m['error']}"))
            else:
                out.set_result(m)
        self._pump()

    def _die(self, e):
        if self._dead:
            return
        self._dead = e
        while self._queue:
            _t, _g, fut = self._queue.popleft()
            if not fut.done():
                fut.set_exception(e)

    def cancel(self, group):
        """Drop the group's queued tasks; tasks already running finish normally."""
        self._cancelled.add(group)
        keep = deque()
        while self._queue:
            item = self._queue.popleft()
            if item[1] == group:
                item[2].set_result(None)
            else:
                keep.append(item)
        self._queue = keep

    def close(self):
        self._ex.shutdown(wait=True, cancel_futures=True)
