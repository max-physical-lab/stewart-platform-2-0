"""catching/offtick.py's worker and what goes over its pipe.

A plan's state is mostly paths (catching/traj.py), and a path keeps every segment since the re-arm: pickled whole,
the state cost the tick thread up to ~1 ms to send and as much to read back. Segments are never changed (Seg is
frozen; path copies and path_until share them), so each side keeps the ones it has seen under a key (`Wire`) and a
known one crosses as its key: only new segments cross whole. Both sides drop theirs when Catch re-arms or hands off
(`reset`)."""

from __future__ import annotations

import atexit
import importlib
import io
import multiprocessing as mp
import os
import pickle
import threading
import time
import traceback
from collections import deque

from host.flightkernel import PlanSurface

from .traj import Seg

_WORKER: dict = {}  # (pid, name) -> (process, connection): one of each per process, its kernels and tables loaded once
_LOCK = threading.Lock()
_CALLS = threading.Lock()  # the "calls" worker's pipe: a message and its answer  # one start at a time (prestart's thread and the first call)
TIMEOUT = 10.0  # s: no answer in this long (proc and model wait for one) is a stuck worker (a plan takes ≤ ~0.1 s)
START = 120.0  # s: its start (numba's cache, the assets' tables; a cold cache compiles)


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
        skip = self.SKIP + getattr(f, "OFF_SKIP", ())  # (a filter's own learners' state: not the prediction's)
        self.state = {k: v for k, v in f.__dict__.items() if k not in skip}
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


def _job(wire: Wire, Catch, fresh, cls, blob, kind, args, early, reset):
    if reset:  # (a re-arm, a hand-off, a new Catch: the assets read anew if a rebuild changed them, as Catch() does)
        wire.reset()
        fresh()
        if (warm := getattr(cls, "off_warm", None)) is not None:  # (Return's tables and kernels)
            warm()
    state = wire.loads(blob)
    c = object.__new__(cls)
    c.__dict__.update(state)
    state["flight"].compute(PlanSurface(c, Catch._surface))  # (on the plan in force at the call, before any take-over)
    if early:
        state.update(getattr(cls, "off_promoted", promoted)(state))
        c.__dict__.update(state)
    before = {k: wire.dumps(v) for k, v in state.items()}
    c.stats = {"plan_s": deque(), "plans": 0, "failed": 0, "jumps": 0, "binding": {}, "early": 0}
    t0 = time.perf_counter()
    getattr(cls, kind)(c, *args)
    dt = time.perf_counter() - t0
    local = ("stats", "flight", *getattr(cls, "OFF_LOCAL", ()))  # (the tick thread keeps its own: not sent back)
    out = {k: v for k, v in c.__dict__.items() if k not in local and (k not in before or wire.dumps(v) != before[k])}
    counts = ("plans", "failed", "jumps", "binding", "early", *getattr(cls, "COUNTS", ()))  # (a mode's own: SteerCatch's)
    return wire.dumps(out), dt, {k: c.stats[k] for k in counts if c.stats.get(k)}


def _serve(conn) -> None:
    """The worker: (class, state, method, args, early, reset) in; what the call changed (against the state, taken
    over first when `early`), its wall time and its stats out; an exception out as ("error", its traceback)."""
    import numpy as np

    from host.catch import Catch

    from .machine import assets, fresh
    from .plan import warm
    from .slide import crank_ok

    fresh()
    warm()
    crank_ok(np.zeros((1, 6)), np.zeros((1, 6)))  # the IK's kernels loaded
    from .steerdrive import _model
    from .tiltcap import TableError, caps

    try:  # steer's certified tilt table (catching/tiltcap.py), read before its first plan
        caps(np.zeros((1, 6)))
        _model()  # (the drive check's dynamics, built once)
    except TableError:  # (no home.tilt: a mode that plans none, Return's; a steer plan raises it then)
        pass
    try:  # the flight filter's kernels (the plans predict with it: flight.at), loaded here, not in a plan's wall time
        from balance.ball import BALLS
        from balance.camera import Camera

        from .tickwarm import warm_flight_kernels

        warm_flight_kernels(Camera(assets()[0]), BALLS["golf"])
    except Exception:
        traceback.print_exc()
    try:  # FilteredCatch's pull-in reads the shield's cap (catching/filtered.py shield_for): the default wait pose's built here
        from .filtered import shield_for
        from .machine import wait_z

        wait = np.asarray(assets()[1]["home"]["pose"], float).copy()
        wait[2] = wait_z()
        shield_for(wait).cap_any(np.zeros((1, 6)))
    except Exception:
        traceback.print_exc()
    wire = Wire(numbering=False)
    conn.send("ready")
    try:  # Rally's planner (host/rallylive.py): its modules imported before its first plan (4 s: the serve's was late). After "ready" and
        from host.rallylive import warm as rally_warm  # Catch's and Return's loads: the modes in use first do not wait behind it to start

        rally_warm()
    except Exception:
        traceback.print_exc()  # (an optimisation: the worker serves Catch and Return without it)
    while (msg := conn.recv()) is not None:
        try:
            conn.send(_job(wire, Catch, fresh, *msg))
        except Exception:  # the host thread raises it (catching/offtick.py reply)
            wire.reset()  # (its keys may be half registered: the host resets on its next call too)
            conn.send(("error", traceback.format_exc()))


class WorkerError(RuntimeError):
    """A worker failed (its traceback), died or did not answer."""


def reply(conn, timeout: float = TIMEOUT, name: str = "plan"):
    """The `name` worker's answer: its exception raised here with its traceback; a dead or silent worker raised as such."""
    try:
        if not conn.poll(timeout):
            w = _WORKER.get((os.getpid(), name))
            raise WorkerError(f"no answer from the {name!r} worker in {timeout} s (alive: {w is not None and w[0].is_alive()})")
        msg = conn.recv()
    except (EOFError, OSError) as e:
        raise WorkerError(f"the {name!r} worker is gone ({type(e).__name__})") from e
    if isinstance(msg, tuple) and msg and msg[0] == "error":
        raise WorkerError(f"the {name!r} worker failed:\n{msg[1]}")
    return msg


def worker(name: str = "plan"):
    """This process's worker (per pid: a forked child starts its own), started on first use and again if it died;
    stopped and joined at exit. The caller compares the connection it holds with this one: a new worker has no
    segments (offwire.Wire), so the next call resets. "plan": the modes' plans (`_serve`); "calls": plain calls
    (`_serve_calls`: host/retlearn.py's contact fits, kept off the planner's queue)."""
    with _LOCK:
        return _worker(name)


def prestart() -> None:
    """The workers started on a thread now, so the first Catch or Return does not wait for a spawn (the live server:
    host/server.py): the planner, and the "calls" worker with Return's contact fits loaded (host/retlearn.py)."""
    threading.Thread(target=_prestart, name="planner-worker-start", daemon=True).start()


def _prestart() -> None:
    worker()
    warm_calls()


def warm_calls() -> None:
    """The "calls" worker, started if it is not, with host/retlearn.py's modules loaded (its first fit would load them)."""
    call(load, ("host.retlearn",), START)


def call(fn, args: tuple, timeout: float = TIMEOUT) -> tuple:
    """fn(*args) in the "calls" worker -> (its result, its wall time there); one call at a time on its pipe (the
    server's prestart and the session's first fit may meet)."""
    conn = worker("calls")
    with _CALLS:
        conn.send((fn, args))
        return reply(conn, timeout, "calls")


def load(name: str) -> None:
    """A module imported (in the "calls" worker: returns nothing, a module does not pickle)."""
    importlib.import_module(name)


def _worker(name: str = "plan"):
    pid = os.getpid()
    w = _WORKER.get((pid, name))
    if w is not None and w[0].is_alive():
        return w[1]
    if w is not None:
        w[1].close()
    ctx = mp.get_context("spawn")
    a, b = ctx.Pipe()
    p = ctx.Process(target=_serve if name == "plan" else _serve_calls, args=(b,), daemon=True)
    p.start()
    b.close()
    if reply(a, START) != "ready":
        raise WorkerError(f"the {name!r} worker did not start")
    if not _WORKER:
        atexit.register(_stop)
    _WORKER[(pid, name)] = (p, a)
    return a


def _stop() -> None:
    for key in [k for k in _WORKER if k[0] == os.getpid()]:
        p, a = _WORKER.pop(key)
        try:
            a.send(None)
        except (OSError, ValueError):
            pass
        p.join(2.0)
        if p.is_alive():
            p.terminate()


def _serve_calls(conn) -> None:
    """The "calls" worker: (function, args) in (a module-level function: pickled by name); (its result, its wall
    time) out; an exception out as ("error", its traceback)."""
    conn.send("ready")
    while (msg := conn.recv()) is not None:
        try:
            fn, args = msg
            t0 = time.perf_counter()
            out = fn(*args)
            conn.send((out, time.perf_counter() - t0))
        except Exception:  # the host thread raises it (reply)
            conn.send(("error", traceback.format_exc()))
