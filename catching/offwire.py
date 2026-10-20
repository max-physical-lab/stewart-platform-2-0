"""catching/offtick.py's worker and what goes over its pipe.

A plan's state is mostly paths (catching/traj.py), and a path keeps every segment since the re-arm: pickled whole,
the state cost the tick thread up to ~1 ms to send and as much to read back. Segments are never changed (Seg is
frozen; path copies and path_until share them), so each side keeps the ones it has seen under a key (`Wire`) and a
known one crosses as its key: only new segments cross whole. Both sides drop theirs when Catch re-arms or hands off
(`reset`)."""

from __future__ import annotations

import io
import multiprocessing as mp
import pickle
import time
from collections import deque

from host.flightkernel import PlanSurface

from .traj import Seg

_WORKER: list = []  # (process, connection): one per process, its kernels and tables loaded once


class Wire:
    """One side's segments by key. The tick thread numbers the segments it sends (`new`: key, t0, t1, c; known: the
    key); the worker sends back the ones it was sent as their keys and its own new ones whole."""

    def __init__(self, numbering: bool):
        self.numbering = numbering
        self.by_key: dict[int, Seg] = {}
        self.key: dict[int, int] = {}  # id(seg) -> key (by_key holds the segment: its id is not reused)

    def reset(self) -> None:
        self.by_key.clear()
        self.key.clear()

    def _keep(self, k: int, seg: Seg) -> None:
        self.by_key[k] = seg
        self.key[id(seg)] = k

    def dumps(self, obj) -> bytes:
        buf = io.BytesIO()
        p = pickle.Pickler(buf, pickle.HIGHEST_PROTOCOL)

        def pid(o):
            if type(o) is not Seg:
                return None
            k = self.key.get(id(o))
            if k is not None:
                return k
            if not self.numbering:
                return None
            k = len(self.by_key)
            self._keep(k, o)
            return (k, o.t0, o.t1, o.c)

        p.persistent_id = pid  # pyright: ignore[reportAttributeAccessIssue]
        p.dump(obj)
        return buf.getvalue()

    def loads(self, blob: bytes):
        u = pickle.Unpickler(io.BytesIO(blob))

        def load(pid):
            if isinstance(pid, int):
                return self.by_key[pid]
            k, t0, t1, c = pid
            seg = Seg(t0, t1, c)
            self._keep(k, seg)
            return seg

        u.persistent_load = load  # pyright: ignore[reportAttributeAccessIssue]
        return u.load()


class Est:
    """The flight filter as a plan reads it: its estimate at the call's time (host/flight.py at), predicted in the
    worker from the filter's state (`compute`, on the plan in force at the call): the prediction is 1 ms RK4 substeps
    in Python from the last frame's exposure, ~0.4 ms of the tick thread's time a frame (20–40 ms of latency), up to
    ~3 ms after a gap."""

    SKIP = ("cam", "surface", "_log", "_rays")  # the camera, the plan's surface (the worker's own), late observations

    def __init__(self, f, now: float):
        self.cls, self.now, self.est = type(f), now, None
        self.state = {k: v for k, v in f.__dict__.items() if k not in self.SKIP}
        self.x, self.bounces, self.resets = f.x, f.bounces, f.resets

    def compute(self, surface) -> None:
        f = object.__new__(self.cls)
        f.__dict__.update(self.state)
        f.surface = surface
        self.est, self.state = f.at(self.now), None

    def at(self, t: float) -> dict:
        if t != self.now or self.est is None:
            raise ValueError(f"a plan read the flight at {t}: the call's time is {self.now}, computed {self.est is not None}")
        return self.est


def promoted(state: dict) -> dict:
    """The pending plan (and its slide) in force now: pose for pose the plan in force up to its start (each is the
    one before it up to there, cut at its start + lag), so a replan from it starts at its own call + plan_delay, not
    at the pending one's (frames 8.3 ms apart, plan_delay 10 ms: that left the worker 1.7 ms)."""
    out = {}
    if state.get("pending") is not None:
        _, out["path"], out["events"] = state["pending"]
        out["pending"] = None
    if state.get("slid") is not None:
        _, out["xs"], out["ys"] = state["slid"]
        out["slid"] = None
    return out


def _serve(conn) -> None:
    """The worker: (class, state, method, args, early, reset) in; what the call changed (against the state, taken
    over first when `early`), its wall time and its stats out."""
    import numpy as np  # noqa: PLC0415

    from .machine import fresh  # noqa: PLC0415
    from .plan import warm  # noqa: PLC0415
    from .slide import crank_ok  # noqa: PLC0415

    fresh()
    warm()
    crank_ok(np.zeros((1, 6)), np.zeros((1, 6)))  # the IK's kernels loaded
    wire = Wire(numbering=False)
    conn.send("ready")
    while (msg := conn.recv()) is not None:
        cls, blob, kind, args, early, reset = msg
        if reset:
            wire.reset()
        state = wire.loads(blob)
        c = object.__new__(cls)
        c.__dict__.update(state)
        state["flight"].compute(PlanSurface(c))  # (on the plan in force at the call, before any take-over)
        if early:
            state.update(promoted(state))
            c.__dict__.update(state)
        before = {k: wire.dumps(v) for k, v in state.items()}
        c.stats = {"plan_s": deque(), "plans": 0, "failed": 0, "jumps": 0}
        t0 = time.perf_counter()
        getattr(cls, kind)(c, *args)
        dt = time.perf_counter() - t0
        out = {k: v for k, v in c.__dict__.items()
               if k not in ("stats", "flight") and (k not in before or wire.dumps(v) != before[k])}
        conn.send((wire.dumps(out), dt, {k: c.stats[k] for k in ("plans", "failed", "jumps")}))


def worker():
    """This process's worker (started on first use; it dies with the process)."""
    if not _WORKER:
        ctx = mp.get_context("spawn")
        a, b = ctx.Pipe()
        p = ctx.Process(target=_serve, args=(b,), daemon=True)
        p.start()
        if a.recv() != "ready":
            raise RuntimeError("the planner worker did not start")
        _WORKER.append((p, a))
    return _WORKER[0][1]
