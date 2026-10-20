"""Off-tick planning: Catch's plans made off the host's tick thread, handed to it at a tick boundary.

The host ticks at 800 Hz (1.25 ms); a replan (catching/plan.py, and the slide's and steer's checks) takes 1–40 ms
of wall time. Its semantics already leave it room: a frame's plan is in force `plan_delay` s after the frame
(host/catch.py), cut from the plan as it will stand then. `offtick(cls)` is a Catch class whose planning calls
(a frame's or a view's `_plan`, a held ball's `_aim`) go to a worker process with the mode's planning state (every
attribute but the tick thread's own, KEEP; the flight filter as its estimate at the call's time) and whose
tick applies what the plan changed:

- "proc": the worker, waited for and applied at once: the round trip alone, bit for bit Catch's own
  (tests/test_offtick.py);
- in "model" and "wall" the worker first takes over the pending plan (`promoted`): a replan starts at its own call +
  plan_delay, as the frame's plan should (Catch cuts a replan of a pending plan at that one's start, `plan_delay` −
  8.3 ms after the frame: in the worker's time that left 1.7 ms and 1177 of 2766 plans came back stale);
- "model": the worker, waited for, applied at the first tick at or after the call + the round trip's wall time:
  the live host's timing on the plant's clock, whatever the run's real-time factor;
- "wall": the worker, applied at the first tick it is back by (the live host).

A result is dropped as `late` when it is back after its plan was due (the call + plan_delay; a held ball's aim is
planned from then on, not from the call), and as `stale` when the tick thread replaced, since the call, anything
it changed (a pending plan taken over) or re-armed or handed off: it was planned from a state that is gone. A call
while one is out is skipped (`busy`): the next frame replans. `timed` keeps the host thread's time per tick.
"""

from __future__ import annotations

import multiprocessing as mp
import pickle
import time
from collections import deque

MODES = ("proc", "model", "wall")
KEEP = frozenset({"balance", "cam", "flight", "stats", "past", "hand_offs", "seen", "approach", "blend", "_off"})
STATS = 20000  # as host/catch.py's
_MISSING = object()
_WORKER: list = []  # (process, connection): one per process, its kernels and tables loaded once


class Est:
    """The flight filter as a plan reads it: its estimate at the call's time (host/flight.py at)."""

    def __init__(self, f, now: float):
        self.x = None if f.x is None else f.x.copy()
        self.bounces, self.resets, self.now, self.est = f.bounces, f.resets, now, f.at(now)

    def at(self, t: float) -> dict:
        if t != self.now:
            raise ValueError(f"a plan read the flight at {t}, the call's time is {self.now}")
        return self.est


def _serve(conn) -> None:
    """The worker: (class, state, method, args) in; what the call changed, its wall time and its stats out."""
    import numpy as np  # noqa: PLC0415

    from .machine import fresh  # noqa: PLC0415
    from .plan import warm  # noqa: PLC0415
    from .slide import crank_ok  # noqa: PLC0415

    fresh()
    warm()
    crank_ok(np.zeros((1, 6)), np.zeros((1, 6)))  # the IK's kernels loaded
    conn.send("ready")
    while (msg := conn.recv()) is not None:
        cls, blob, kind, args, early = msg
        state = pickle.loads(blob)
        before = {k: pickle.dumps(v) for k, v in state.items()}
        c = object.__new__(cls)
        c.__dict__.update(state)
        if early:
            c.__dict__.update(promoted(state))
        c.stats = {"plan_s": deque(), "plans": 0, "failed": 0, "jumps": 0}
        t0 = time.perf_counter()
        getattr(cls, kind)(c, *args)
        dt = time.perf_counter() - t0
        out = {k: v for k, v in c.__dict__.items()
               if k not in ("stats", "flight") and (k not in before or pickle.dumps(v) != before[k])}
        conn.send((pickle.dumps(out), dt, {k: c.stats[k] for k in ("plans", "failed", "jumps")}))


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


class OffTick:
    """Mixed in before a Catch class (`offtick`): its planning calls off the tick thread (module doc)."""

    _base: type
    _off: dict
    stats: dict
    spec: object
    flight: object

    def offtick(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"planner {mode!r}: one of {MODES}")
        self._off = {"mode": mode, "out": None, "gen": 0, "waited": 0.0, "conn": worker()}
        self.stats.update(late=0, stale=0, busy=0, rtt_s=deque(maxlen=STATS), step_s=deque(maxlen=STATS))

    def _plan(self, now: float) -> None:
        self._call("_plan", now, now + self.spec.plan_delay, (now,))  # pyright: ignore[reportAttributeAccessIssue]

    def _aim(self, now: float, xy) -> None:
        due = now + self.spec.plan_delay  # pyright: ignore[reportAttributeAccessIssue]
        self._call("_aim", now, due, (now if self._off["mode"] == "proc" else due, xy))

    def _call(self, kind: str, now: float, due: float, args: tuple) -> None:
        o = self._off
        if o["out"] is not None:
            self.stats["busy"] += 1
            return
        t0 = time.perf_counter()
        state = {k: v for k, v in self.__dict__.items() if k not in KEEP}
        state["flight"] = Est(self.flight, now)
        o["conn"].send((self._base, pickle.dumps(state), kind, args, o["mode"] != "proc"))
        o["out"] = {"due": due, "refs": state, "gen": o["gen"], "t0": t0, "at": now, "back": None}
        if o["mode"] != "wall":  # waited for here (the live host does not: not the tick thread's time)
            out = o["out"]
            self._back(out, o["conn"].recv())
            o["waited"] += out["rtt"]
            if o["mode"] == "proc":
                self._take(now)

    def _back(self, out: dict, msg) -> None:
        out["rtt"] = time.perf_counter() - out["t0"]
        out["msg"] = msg
        self.stats["rtt_s"].append(out["rtt"])
        self.stats["plan_s"].append(msg[1])

    def _take(self, t: float) -> None:
        """At a tick: the result that is back, applied (or dropped: module doc)."""
        o = self._off
        out = o["out"]
        if out is None:
            return
        if o["mode"] == "wall" and "msg" not in out:
            if not o["conn"].poll():
                if t > out["due"]:  # it can only be late now: dropped when it is back
                    out["late"] = True
                return
            self._back(out, o["conn"].recv())
            out["at"] = t
        elif o["mode"] == "model" and t < out["at"] + out["rtt"] - 1e-12:
            return
        o["out"] = None
        blob, _, st = out["msg"]
        if out.get("late") or t > out["due"] + 1e-12:
            self.stats["late"] += 1
            return
        changed, refs = pickle.loads(blob), out["refs"]
        early = promoted(refs) if o["mode"] != "proc" else {}  # what this thread's own take-over of it leaves
        if out["gen"] != o["gen"] or any(self.__dict__.get(k, _MISSING) is not refs.get(k, _MISSING)
                                         and (k not in early or self.__dict__.get(k, _MISSING) is not early[k])
                                         for k in changed):
            self.stats["stale"] += 1
            return
        self.__dict__.update(changed)
        for k, v in st.items():
            self.stats[k] += v

    def pose(self, t: float, host):
        self._take(t)
        return super().pose(t, host)  # pyright: ignore[reportAttributeAccessIssue]

    def _rearm(self, t: float, z: float) -> None:
        self._off["gen"] += 1
        super()._rearm(t, z)  # pyright: ignore[reportAttributeAccessIssue]

    def _hand_off(self, t: float, host, est: dict) -> None:
        self._off["gen"] += 1
        super()._hand_off(t, host, est)  # pyright: ignore[reportAttributeAccessIssue]


def offtick(cls: type) -> type:
    """`cls` (a module-level Catch class: the worker imports it) with its planning off the tick thread."""
    return type(f"OffTick{cls.__name__}", (OffTick, cls), {"_base": cls})


def timed(host, catch) -> None:
    """stats["step_s"]: the host thread's time per tick, its tick (the mode's pose, the IK) and the frames since the last
    one (proc and model wait for the worker in a frame: that wait not, the live host does not wait)."""
    tick, frame, o, acc = host.tick, host.frame, catch._off, [0.0]

    def frame_(f) -> None:
        t0, o["waited"] = time.perf_counter(), 0.0
        frame(f)
        acc[0] += time.perf_counter() - t0 - o["waited"]

    def tick_(t: float, status):
        t0 = time.perf_counter()
        q = tick(t, status)
        catch.stats["step_s"].append(time.perf_counter() - t0 + acc[0])
        acc[0] = 0.0
        return q

    host.tick, host.frame = tick_, frame_


def metrics(catch) -> dict:
    """The tick thread's cost and the plans' fate (catching/trial.py metrics)."""
    s = catch.stats
    if "step_s" not in s:
        return {}
    import numpy as np  # noqa: PLC0415

    step = np.array(s["step_s"]) if s["step_s"] else np.zeros(1)
    return {"planner": catch._off["mode"], "step_us_max": 1e6 * float(step.max()),
            "step_us_p99": 1e6 * float(np.percentile(step, 99)), "late": s["late"], "stale": s["stale"],
            "busy": s["busy"], "rtt_ms_max": 1e3 * max(s["rtt_s"], default=0.0)}
