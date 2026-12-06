"""The shadow's live feed: the wire tap's records and the host's facts go to the shadow's child process
(host/shadow/engine.py Shadow, a host/base/worker.py Worker) at FEED_HZ, and its answer is the frame's `shadow` block. A companion of the served
session (the served session's `companions`: started and stopped with its threads), on or off by the `shadow` verb. The parent moves bytes and
numbers only; the child runs the simulator. No simulator is imported here."""

from __future__ import annotations

import concurrent.futures
import logging
import os
import threading
import time

from host import jsonlog
import numpy as np

from host.contract.verbs import PLATFORM
from host.base.worker import Worker

from host.link.wiretap import WireTap

ENV = "SP2_SHADOW"
FEED_HZ = 20.0  # Hz: the feed's period
SHADOW_QOS = 0x11  # the child's QoS class: utility, below the live threads' (whether the background class 0x09 is enough is not measured)
BACKLOG_S = 4.0  # s a call may stay unanswered before it is cancelled (its records go: the shadow re-anchors, `gap`)
STALE_S = 0.5  # s without an answer from the child: the block says lost
BASE_N = 8000  # ticks the baseline lateness is taken over (before the child starts)
PAUSE_S, RESUME_S = 2.0, 10.0  # s the tick stays late before the feed pauses; s it stays calm before it resumes
LATE_X, CALM_X = 1.5, 1.2  # × the baseline p99: over LATE_X (and + 0.1 ms) is late, under CALM_X is calm


class Lateness:
    """While the machine is not off (`disarm` when it is): the feed pauses when the tick runs late (p99 over max(LATE_X × baseline, baseline + 0.1) ms for PAUSE_S, or a new
    overrun) and resumes once p99 has stayed under CALM_X × baseline for RESUME_S. Pure: update() takes the readings and
    returns "pause", "resume" or None. No readings yet (p99 None): nothing decided."""

    def __init__(self, baseline_p99: float | None, overruns: int):
        base = 0.0 if baseline_p99 is None else float(baseline_p99)
        self.limit, self.calm = max(LATE_X * base, base + 0.1), CALM_X * base
        self.overruns = overruns
        self.over_since: float | None = None
        self.calm_since: float | None = None
        self.why: str | None = None  # the pause's reason, None while running

    def disarm(self, overruns: int) -> str | None:
        """The machine is off: a late tick drives nothing, so nothing pauses (overruns then come from the host's load, not the shadow's,
        and the rule would hold the shadow paused for as long as anything else runs). "resume" when it was paused; counts start afresh."""
        was = self.why
        self.overruns, self.why, self.over_since, self.calm_since = overruns, None, None, None
        return None if was is None else "resume"

    def update(self, t: float, p99: float | None, overruns: int) -> str | None:
        new_overrun = overruns > self.overruns
        self.overruns = overruns
        if p99 is None:
            return None
        if self.why is None:
            if p99 > self.limit:
                self.over_since = t if self.over_since is None else self.over_since
            else:
                self.over_since = None
            if new_overrun:
                self.why = "the tick overran its period"
            elif self.over_since is not None and t - self.over_since >= PAUSE_S:
                self.why = f"tick p99 {p99:.2f} ms over {self.limit:.2f} ms for {PAUSE_S:g} s"
            if self.why is not None:
                self.over_since, self.calm_since = None, None
                return "pause"
            return None
        if new_overrun or p99 >= self.calm:
            self.calm_since = None
            return None
        self.calm_since = self.calm_since if self.calm_since is not None else t
        if t - self.calm_since >= RESUME_S:
            self.why, self.calm_since = None, None
            return "resume"
        return None


def enabled(kind: str, rig: str) -> bool:
    """SP2_SHADOW=1 turns it on (0, the default, is off). Not on the crank-level rig."""
    v = os.environ.get(ENV, "0")
    if v not in ("0", "1"):
        raise ValueError(f"{ENV}={v!r}: 0 or 1")
    return v == "1" and rig == PLATFORM


class ShadowFeed:
    """One served session's shadow: its tap on the machine, its child, and the feed thread. `live` is the session's RealLive.

    All mutable feed state (`on`, `pending`, `last`, `block_at`, `error`, `gap`, `dropped_seen`, `lateness`, `machine.tap`) is
    serialized by `_lock` (a leaf lock: never held across `Worker` IPC or session status calls). `_gen` bumps whenever the feed
    turns off or pauses so an in-flight worker answer from an earlier generation is discarded instead of reviving stale state."""

    def __init__(self, live, fit: dict | None = None):
        self.live = live
        self.fit = fit  # the calibrated plant's servo fit (plantver.fit_from_calibration), None: nominal
        self.tap = WireTap(live.session.clock)
        self.worker: Worker | None = None
        self.on = False
        self.pending = None  # the call in flight (a CallFuture), None when the feed is free
        self.sent_at = 0.0
        self.last: dict | None = None  # the child's newest block
        self.block_at = 0.0  # perf_counter of `last`
        self.error: str | None = None  # the last call's failure (the block says so)
        self._off_why: str | None = None  # the last status read's failure, said once per change (_off)
        self.dropped_seen = 0  # the tap's drop count at the last call: a rise is a gap
        self.gap = False  # set when a call is cancelled: the next call says so
        self.lateness: Lateness | None = None  # built at start, from the baseline taken before the child spawns
        self._lock = threading.Lock()
        self._gen = 0
        self._seq = 0
        self._answered_seq = 0
        self._dispatching = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the companion's lifecycle (RealLive.start / stop) ----
    def start(self) -> None:
        s = self.live.session
        if self.lateness is None:  # the baseline: the tick as it runs before the child (and the feed) load it
            base = s.runner.recent(BASE_N)
            with self._lock:
                if self.lateness is None:
                    self.lateness = Lateness(base["p99_ms"], base["overruns"])
        if self.worker is None and not self._stop.is_set():
            host = s.host
            cal = None if host.cal is None else np.array(host.cal, float)
            w = Worker("host.shadow.engine:Shadow", self.live.rig, cal, None if self.fit is None else {"fit": self.fit}, qos=SHADOW_QOS)
            discard = False
            with self._lock:
                if self._stop.is_set() or self.worker is not None:
                    discard = True
                else:
                    self.worker = w
            if discard:
                w.close()
                return
        self.set(True)
        with self._lock:
            if self._stop.is_set() or self._thread is not None:
                return
            t = threading.Thread(target=self._run, name="shadow-feed", daemon=True)
            t.start()
            self._thread = t

    def stop(self) -> None:
        """The tap comes off the machine first, then the feed and the child go: nothing of the shadow costs anything after."""
        self._stop.set()
        self.set(False)
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(2.0)
        with self._lock:
            worker, self.worker = self.worker, None
            self._gen += 1
            self.pending, self.last, self.error = None, None, None
        if worker is not None:
            worker.close()

    def set(self, on: bool) -> None:
        """The shadow on or off: the tap on the machine, the child's gate. Off: no records, no calls, no block."""
        s = self.live.session
        to_cancel = None
        with self._lock:
            if on and self._stop.is_set():
                return
            self.on = on
            worker = self.worker
            if on:
                paused = self.lateness is not None and self.lateness.why is not None
                if not paused:
                    s.machine.tap = self.tap
                    if worker is not None:
                        worker.gate.set()
            else:
                self._gen += 1
                s.machine.tap = None
                if worker is not None:
                    worker.gate.clear()
                self.tap.drain()
                self.dropped_seen = self.tap.dropped
                self.gap = True
                to_cancel = self.pending
                self.last, self.pending, self.error = None, None, None
        if to_cancel is not None and worker is not None and not to_cancel.done():
            worker.cancel(to_cancel)

    # ---- the feed ----
    def _run(self) -> None:
        while not self._stop.wait(1.0 / FEED_HZ):
            with self._lock:
                active, gen = (self.on and self.worker is not None), self._gen
            if active:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 the block says why; the thread goes on
                    with self._lock:
                        if self.on and self._gen == gen:
                            self.error = f"{type(e).__name__}: {e}"

    def _off(self, s) -> bool:
        """The guard holds the tick while it drives: armed unless the G474 says off (a status that cannot be read is not off)."""
        try:
            off = s.status().state == "off"
        except Exception as e:  # noqa: BLE001 no status: armed (the safe side), said once per change of reason
            why = f"{type(e).__name__}: {e}"
            if why != self._off_why:
                self._off_why = why
                jsonlog.event(logging.getLogger(__name__), logging.WARNING, "status_unreadable", f"shadow: status unreadable, guard armed ({why})")
            return False
        self._off_why = None
        return off

    def _step_lateness_locked(self, s, recent: dict, is_off: bool):
        """Advance the lateness guard under `_lock`. Returns (paused_now, to_cancel)."""
        if self.lateness is None or self.worker is None:
            return False, None
        ev = self.lateness.disarm(recent["overruns"]) if is_off else self.lateness.update(time.perf_counter(), recent["p99_ms"], recent["overruns"])
        to_cancel = None
        if ev == "pause":
            s.machine.tap = None
            self.worker.gate.clear()
            self._gen += 1
            to_cancel, self.pending = self.pending, None
        elif ev == "resume":
            s.machine.tap = self.tap
            self.worker.gate.set()
            self.gap = True  # the child re-anchors: the records it missed are gone
        return self.lateness.why is not None, to_cancel

    def _prepare_call_locked(self, s, recent: dict, is_off: bool):
        """Under `_lock`: advance lateness, check pending backlog, and prepare the next worker call.
        Returns (cancel_pair, dispatch_tuple): at most one is non-None."""
        if not self.on or self.worker is None or self._dispatching:
            return None, None
        worker = self.worker
        paused, pause_cancel = self._step_lateness_locked(s, recent, is_off)
        if paused:
            return (worker, pause_cancel) if pause_cancel is not None else None, None
        if self.pending is not None:
            if not self.pending.done():
                if time.perf_counter() - self.sent_at > BACKLOG_S:
                    self.gap = True
                    return (worker, self.pending), None
                return None, None
            self.pending = None
        recs = self.tap.drain()
        dropped = self.tap.dropped
        gap = self.gap or dropped != self.dropped_seen
        self.gap, self.dropped_seen = False, dropped
        host = s.host
        info = {
            "theta": float(host.sync.theta or 0.0),
            "paused": False,
            "cal": None if host.cal is None else np.array(host.cal, float),
            "gap": gap,
            "recent": recent,
            "tap_dropped": dropped,
        }
        self._dispatching = True
        self._seq += 1
        self.sent_at = time.perf_counter()
        return None, (worker, self._gen, self._seq, recs, info)

    def _dispatch(self, worker: Worker, gen: int, seq: int, recs: list, info: dict) -> None:
        """Send one prepared batch to `worker` outside `_lock` and install `pending` unless generation moved on."""
        try:
            fut = worker.call("feed", recs, info)
        except BaseException:
            with self._lock:
                self._dispatching = False
                if recs or info["gap"]:
                    self.gap = True
            raise
        with self._lock:
            self._dispatching = False
            stale = self._gen != gen or not self.on or self.worker is not worker
            if stale:
                if recs or info["gap"]:
                    self.gap = True
            else:
                self.pending = fut
        if stale:
            if not fut.done():
                worker.cancel(fut)
        else:
            fut.add_done_callback(lambda f, g=gen, q=seq: self._answer(f, g, q))

    def tick(self) -> None:
        """One feed step: the records the tap holds, and the facts, to the child (one call at a time). While the tick runs late, the feed is paused: the tap is off the machine and the child's gate is closed, so it holds with no CPU."""
        s = self.live.session
        with self._lock:
            if not self.on or self.worker is None or self._dispatching:
                return
            has_lateness = self.lateness is not None
        recent = s.runner.recent()
        is_off = self._off(s) if has_lateness else False
        with self._lock:
            to_cancel, dispatch = self._prepare_call_locked(s, recent, is_off)
        if to_cancel is not None:
            worker, pend = to_cancel
            if not pend.done():
                worker.cancel(pend)
            return
        if dispatch is not None:
            self._dispatch(*dispatch)

    def _answer(self, f, gen: int, seq: int) -> None:
        try:
            res, err = f.result(), None
        except concurrent.futures.CancelledError:
            res, err = None, "CancelledError: cancelled"
        except Exception as e:  # noqa: BLE001 a cancelled or failed call: the block says lost until the next answer
            res, err = None, f"{type(e).__name__}: {e}"
        with self._lock:
            if gen != self._gen or not self.on or seq < self._answered_seq:
                return
            self._answered_seq = seq
            if err is None:
                self.last, self.error = res, None
                self.block_at = time.perf_counter()
            else:
                self.error = err

    # ---- what the frame and the hello say ----
    def block(self) -> dict | None:
        """frame.shadow: None while off; paused while the tick runs late; else the child's newest block, or lost when no
        answer came for STALE_S."""
        with self._lock:
            if not self.on:
                return None
            if self.lateness is not None and self.lateness.why is not None:
                return {"state": "paused", "why": self.lateness.why, "t": None}
            if self.last is None or time.perf_counter() - self.block_at > STALE_S:
                why = "no answer from the shadow" if self.error is None else f"the shadow failed: {self.error}"
                return {"state": "lost", "why": why, "t": None}
            return self.last

    def hello(self) -> dict:
        with self._lock:
            return {"on": self.on}
