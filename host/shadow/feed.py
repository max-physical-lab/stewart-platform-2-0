"""The shadow's live feed: the wire tap's records and the host's facts go to the shadow's child process
(host/shadow/engine.py Shadow, a host/base/worker.py Worker) at FEED_HZ, and its answer is the frame's `shadow` block. A companion of the served
session (the served session's `companions`: started and stopped with its threads), on or off by the `shadow` verb. The parent moves bytes and
numbers only; the child runs the simulator. No simulator is imported here."""

from __future__ import annotations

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
    """One served session's shadow: its tap on the machine, its child, and the feed thread. `live` is the session's RealLive."""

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
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the companion's lifecycle (RealLive.start / stop) ----
    def start(self) -> None:
        if self.lateness is None:  # the baseline: the tick as it runs before the child (and the feed) load it
            base = self.live.session.runner.recent(BASE_N)
            self.lateness = Lateness(base["p99_ms"], base["overruns"])
        if self.worker is None:
            host = self.live.session.host
            cal = None if host.cal is None else np.array(host.cal, float)
            self.worker = Worker("host.shadow.engine:Shadow", self.live.rig, cal, None if self.fit is None else {"fit": self.fit}, qos=SHADOW_QOS)
        self.set(True)
        self._thread = threading.Thread(target=self._run, name="shadow-feed", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """The tap comes off the machine first, then the feed and the child go: nothing of the shadow costs anything after."""
        self._stop.set()
        self.set(False)
        if self._thread is not None:
            self._thread.join(2.0)
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def set(self, on: bool) -> None:
        """The shadow on or off: the tap on the machine, the child's gate. Off: no records, no calls, no block."""
        self.live.session.machine.tap = self.tap if on else None
        if self.worker is not None:
            if on:
                self.worker.gate.set()
            else:
                self.worker.gate.clear()
        self.on = on
        if not on:
            self.last, self.pending = None, None

    # ---- the feed ----
    def _run(self) -> None:
        while not self._stop.wait(1.0 / FEED_HZ):
            if self.on and self.worker is not None:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 the block says why; the thread goes on
                    self.error = f"{type(e).__name__}: {e}"

    def _off(self) -> bool:
        """The guard holds the tick while it drives: armed unless the G474 says off (a status that cannot be read is not off)."""
        try:
            off = self.live.session.status().state == "off"
        except Exception as e:  # noqa: BLE001 no status: armed (the safe side), said once per change of reason
            why = f"{type(e).__name__}: {e}"
            if why != self._off_why:
                self._off_why = why
                jsonlog.event(logging.getLogger(__name__), logging.WARNING, "status_unreadable", f"shadow: status unreadable, guard armed ({why})")
            return False
        self._off_why = None
        return off

    def tick(self) -> None:
        """One feed step: the records the tap holds, and the facts, to the child (one call at a time). While the tick runs late, the feed is paused: the tap is off the machine and the child's gate is closed, so it holds with no CPU."""
        if self.worker is None:
            return
        if self.lateness is not None:
            r = self.live.session.runner.recent()
            ev = self.lateness.disarm(r["overruns"]) if self._off() else self.lateness.update(time.perf_counter(), r["p99_ms"], r["overruns"])
            if ev == "pause":
                self.live.session.machine.tap = None
                self.worker.gate.clear()
                self.pending = None
            elif ev == "resume":
                self.live.session.machine.tap = self.tap
                self.worker.gate.set()
                self.gap = True  # the child re-anchors: the records it missed are gone
        if self.lateness is not None and self.lateness.why is not None:
            return
        if self.pending is not None:
            if not self.pending.done():
                if time.perf_counter() - self.sent_at > BACKLOG_S:
                    self.worker.cancel(self.pending)
                    self.gap = True
                return
            self.pending = None
        recs = self.tap.drain()
        dropped = self.tap.dropped
        gap = self.gap or dropped != self.dropped_seen
        self.gap, self.dropped_seen = False, dropped
        host = self.live.session.host
        info = {
            "theta": float(host.sync.theta or 0.0),
            "paused": False,
            "cal": None if host.cal is None else np.array(host.cal, float),
            "gap": gap,
            "recent": self.live.session.runner.recent(),
            "tap_dropped": dropped,
        }
        self.sent_at = time.perf_counter()
        self.pending = self.worker.call("feed", recs, info)
        self.pending.add_done_callback(self._answer)

    def _answer(self, f) -> None:
        try:
            self.last, self.error = f.result(), None
            self.block_at = time.perf_counter()
        except Exception as e:  # noqa: BLE001 a cancelled or failed call: the block says lost until the next answer
            self.error = f"{type(e).__name__}: {e}"

    # ---- what the frame and the hello say ----
    def block(self) -> dict | None:
        """frame.shadow: None while off; paused while the tick runs late; else the child's newest block, or lost when no
        answer came for STALE_S."""
        if not self.on:
            return None
        if self.lateness is not None and self.lateness.why is not None:
            return {"state": "paused", "why": self.lateness.why, "t": None}
        if self.last is None or time.perf_counter() - self.block_at > STALE_S:
            why = "no answer from the shadow" if self.error is None else f"the shadow failed: {self.error}"
            return {"state": "lost", "why": why, "t": None}
        return self.last

    def hello(self) -> dict:
        return {"on": self.on}
