"""Off-tick planning: Catch's plans made off the host's tick thread, handed to it at a tick boundary.

The host ticks at 800 Hz (1.25 ms); a replan (catching/plan.py, and the slide's and steer's checks) takes 1–40 ms
of wall time. Its semantics already leave it room: a frame's plan is in force `plan_delay` s after the frame
(host/catch.py), cut from the plan as it will stand then. `offtick(cls)` is a Catch class whose planning calls
(a frame's or a view's `_plan`, a held ball's `_aim`) go to a worker process with the mode's planning state (every
attribute but the tick thread's own, KEEP; the flight filter as its estimate at the call's time) and whose
tick applies what the plan changed:

- "proc": the worker, waited for and applied at once: the round trip alone, bit for bit Catch's own
  (tests/test_offtick.py);
- in "model" the worker first takes over the pending plan (`promoted`): a replan starts at its own call +
  plan_delay, as the frame's plan should (Catch cuts a replan of a pending plan at that one's start, `plan_delay` −
  8.3 ms after the frame: in the worker's time that left 1.7 ms and 1177 of 2766 plans came back stale);
- "model": the worker, waited for, applied at the first tick at or after the call + the round trip's wall time:
  a real host's timing on the plant's clock, whatever the run's real-time factor. The live session runs it
  (host/automodes.py): its plant's clock is not the wall's (host/clock.py chunks), so a result applied when it is
  back by the wall would land at a time that depends on the session's pace, not on the plan's.
- "wall": the real machine's (its ticks are the wall clock's): sent and not waited for; the first tick that finds the
  answer in (the pipe polled, never blocking) applies it, by the same late and stale rules. A worker found dead is a
  lost plan ("dead"), its successor started at the next call; nothing is raised into the tick.

A result is dropped as `late` when it is back after its plan was due (the call + plan_delay; a held ball's aim is
planned from then on, not from the call), and as `stale` when the tick thread replaced, since the call, anything
it changed (a pending plan taken over) or re-armed or handed off: it was planned from a state that is gone. A call
while one is out is skipped (`busy`): the next frame replans. `timed` keeps the host thread's time per tick.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from .offwire import Est, Wire, promoted, reply, worker

MODES = ("proc", "model", "wall")
KEEP = frozenset({"balance", "cam", "flight", "stats", "past", "hand_offs", "seen", "approach", "blend", "_off"})
TAKES = (("pending", ("path", "events")), ("slid", ("xs", "ys")))  # (a plan waiting, what it takes over when in force)
STATS = 20000  # as host/catch.py's
_MISSING = object()


class OffTick:
    """Mixed in before a Catch class (`offtick`): its planning calls off the tick thread (module doc). Another mode
    (host/returner.py Return) says what differs as class attributes: OFF_KEEP (KEEP), OFF_TAKES (TAKES), OFF_LOCAL
    (what the worker may change that the tick thread keeps its own of) and `off_promoted` (offwire.promoted)."""

    _base: type
    _off: dict
    stats: dict
    spec: object
    flight: object

    def offtick(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"planner {mode!r}: one of {MODES}")
        self._off = {"mode": mode, "out": None, "gen": 0, "waited": 0.0, "conn": worker(), "wire": Wire(True),
                     "reset": True}
        self.stats.update(late=0, stale=0, busy=0, rtt_s=deque(maxlen=STATS), step_s=deque(maxlen=STATS),
                          step_t=deque(maxlen=STATS))
        if (start := getattr(type(self), "off_started", None)) is not None:  # (a mode's own workers, started now)
            start(self)

    def __getstate__(self) -> dict:
        """Pickled without its pipe (the live session's snapshot, host/snapshot.py): its next call takes this process's
        worker and resets the segments' keys (they are ids of this process's objects)."""
        return {**self.__dict__, "_off": {**{k: v for k, v in self._off.items() if k != "thread"}, "conn": None}}

    def _plan(self, now: float) -> None:
        self._call("_plan", now, now + self.spec.plan_delay, (now,))  # pyright: ignore[reportAttributeAccessIssue]

    def _aim(self, now: float, xy) -> None:
        due = now + self.spec.plan_delay  # pyright: ignore[reportAttributeAccessIssue]
        self._call("_aim", now, due, (now if self._off["mode"] == "proc" else due, xy))

    def _call(self, kind: str, now: float, due: float, args: tuple) -> None:
        o = self._off
        th = threading.get_ident()  # one thread plans (the session's: its commands are queued to it, host/live.py);
        assert o.setdefault("thread", th) == th, "catching/offtick.py: a second thread called the mode's planning"
        if o["out"] is not None:
            self.stats["busy"] += 1
            self._lost(kind)
            return
        t0 = time.perf_counter()
        keep = getattr(type(self), "OFF_KEEP", KEEP)
        state = {k: v for k, v in self.__dict__.items() if k not in keep}
        state["flight"] = Est(self.flight, now)
        conn = worker()  # (a dead one is started anew: it holds no segments)
        if conn is not o["conn"]:
            o["conn"], o["reset"] = conn, True
        if o["reset"]:
            o["wire"].reset()
        o["conn"].send((self._base, o["wire"].dumps(state), kind, args, o["mode"] != "proc", o["reset"]))
        o["reset"] = False
        o["out"] = {"due": due, "refs": state, "gen": o["gen"], "t0": t0, "at": now, "back": None, "kind": kind, "msg": None}
        out = o["out"]
        if o["mode"] == "wall":  # taken at a tick (_take), not waited for: `waited` stays 0
            return
        self._back(out, reply(o["conn"]))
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
        if o["mode"] == "wall" and out["msg"] is None and not self._polled(out):
            return
        if o["mode"] == "model" and t < out["at"] + out["rtt"] - 1e-12:
            return
        o["out"] = None
        blob, _, st = out["msg"]
        if t > out["due"] + 1e-12:
            self.stats["late"] += 1
            self._lost(out.get("kind", ""))
            return
        if out["gen"] != o["gen"]:  # re-armed or handed off since (its segment keys are the old ones too)
            self.stats["stale"] += 1
            self._lost(out.get("kind", ""))
            return
        changed, refs = o["wire"].loads(blob), out["refs"]  # (OFF_LOCAL: not sent back, catching/offwire.py _job)
        early = getattr(type(self), "off_promoted", promoted)(refs) if o["mode"] != "proc" else {}  # what this thread's own take-over of it leaves
        if any(self.__dict__.get(k, _MISSING) is not refs.get(k, _MISSING)
                                         and (k not in early or self.__dict__.get(k, _MISSING) is not early[k])
                                         for k in changed):
            self.stats["stale"] += 1
            self._lost(out.get("kind", ""))
            return
        for k, keys in getattr(type(self), "OFF_TAKES", TAKES):  # the one replaced takes over first
            if k in changed and k in early and self.__dict__.get(k) is refs.get(k):  # (here, where the worker did)
                self.__dict__.update({n: early[n] for n in (*keys, k)})
        self.__dict__.update(changed)
        for k, v in st.items():
            if isinstance(v, dict):  # (counts by key: Return's binding)
                for b, n in v.items():
                    self.stats.setdefault(k, {})[b] = self.stats.get(k, {}).get(b, 0) + n
            else:
                self.stats[k] = self.stats.get(k, 0) + v

    def _polled(self, out: dict) -> bool:
        """wall: the answer, if it is in (then `_back`); False while it is not. A dead worker (or a pickled session's
        missing pipe) drops the call as lost "dead"; a worker's exception as lost "error": the tick goes on (False)."""
        o = self._off
        try:
            if not o["conn"].poll(0):
                return False
            msg = o["conn"].recv()
        except (AttributeError, EOFError, OSError):
            o["out"] = None
            self._lost("dead")
            return False
        if isinstance(msg, tuple) and msg and msg[0] == "error":
            o["out"] = None
            self._lost("error")
            return False
        self._back(out, msg)
        return True

    def _lost(self, kind: str) -> None:
        """A call's result dropped (busy, late, stale), by its kind: stats["lost"] (Return's told launch: "_early")."""
        lost = self.stats.setdefault("lost", {})
        lost[kind] = lost.get(kind, 0) + 1

    def expect(self, *a, **k) -> dict:
        """host/extfeed.py expect: in model its plan is the worker's, applied at a tick (if in time): not known
        when it returns, so not "refused" (planned None)."""
        out = super().expect(*a, **k)  # pyright: ignore[reportAttributeAccessIssue]
        if self._off["mode"] != "proc" and self._off["out"] is not None and not out["planned"] \
                and (out.get("why") or "").startswith("refused"):
            out.update(planned=None, why="sent to the planner (catching/offtick.py): applied at a tick, if in time")
        return out

    def pose(self, t: float, host):
        self._take(t)
        return super().pose(t, host)  # pyright: ignore[reportAttributeAccessIssue]

    def _rearm(self, t: float, z: float) -> None:
        self._off["gen"] += 1
        self._off["reset"] = True
        super()._rearm(t, z)  # pyright: ignore[reportAttributeAccessIssue]

    def _hand_off(self, t: float, host, est: dict) -> None:
        self._off["gen"] += 1
        self._off["reset"] = True
        super()._hand_off(t, host, est)  # pyright: ignore[reportAttributeAccessIssue]


def offtick(cls: type) -> type:
    """`cls` (a module-level Catch class: the worker imports it) with its planning off the tick thread: one class per
    `cls`, kept here by its name (a pickle, the live session's snapshot, finds it)."""
    name = f"OffTick{cls.__name__}"
    if (made := globals().get(name)) is None or made._base is not cls:
        made = globals()[name] = type(name, (OffTick, cls), {"_base": cls, "__module__": __name__})
    return made


def timed(host, catch) -> None:
    """stats["step_s"]: the host thread's time per tick, its tick (the mode's pose, the IK) and the frames since the last
    one (proc and model wait for the worker in a frame: that wait not, it is the worker's time, not the tick's)."""
    tick, frame, o, acc = host.tick, host.frame, catch._off, [0.0]

    def frame_(f) -> None:
        t0, o["waited"] = time.perf_counter(), 0.0
        frame(f)
        acc[0] += time.perf_counter() - t0 - o["waited"]

    def tick_(t: float, status):
        t0, w0 = time.perf_counter(), o["waited"]
        q = tick(t, status)  # (a mode may wait for a worker in its tick too: Return's contact fits, host/retlearn.py)
        catch.stats["step_s"].append(time.perf_counter() - t0 - (o["waited"] - w0) + acc[0])
        catch.stats["step_t"].append(t)
        acc[0] = 0.0
        return q

    host.tick, host.frame = tick_, frame_


def metrics(catch, t0: float = 0.0) -> dict:
    """The tick thread's cost and the plans' fate (catching/trial.py metrics)."""
    s = catch.stats
    if "step_s" not in s:
        return {}
    import numpy as np

    step = np.array(s["step_s"]) if s["step_s"] else np.zeros(1)
    i = int(step.argmax())
    return {"planner": catch._off["mode"], "step_us_max": 1e6 * float(step.max()),
            "step_max_at": float(s["step_t"][i]) - t0 if s["step_t"] else None,  # s from the release
            "step_us_p99": 1e6 * float(np.percentile(step, 99)), "late": s["late"], "stale": s["stale"],
            "busy": s["busy"], "plans_lost": dict(s.get("lost", {})), "rtt_ms_max": 1e3 * max(s["rtt_s"], default=0.0)}
