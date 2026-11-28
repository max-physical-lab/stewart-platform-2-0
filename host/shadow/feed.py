"""The shadow's live feed (docs/unify-plan/05 P2.4c): the wire tap's records and the host's facts go to the shadow's child process
(host/shadow/engine.py Shadow, a host/worker.py Worker) at HZ, and its answer is the frame's `shadow` block. A companion of the served
session (realrig's `companions`: started and stopped with its threads), on or off by the `shadow` verb. The parent moves bytes and
numbers only; the child runs the simulator. No simulator is imported here."""

from __future__ import annotations

import os
import threading
import time

import numpy as np

from host.verbs import PLATFORM
from host.worker import Worker

from .wiretap import WireTap

ENV = "SP2_SHADOW"
HZ = 20.0  # Hz: the feed's period
SHADOW_QOS = 0x11  # the child's QoS class: utility, below the live threads' (Q7 measures whether background 0x09 is enough)
BACKLOG_S = 4.0  # s a call may stay unanswered before it is cancelled (its records go: the shadow re-anchors, `gap`)
STALE_S = 0.5  # s without an answer from the child: the block says lost


def enabled(kind: str, rig: str) -> bool:
    """SP2_SHADOW=1 turns it on (0, the default, is off). Never on the sim, nor on the crank-level rig before P2.8."""
    v = os.environ.get(ENV, "0")
    if v not in ("0", "1"):
        raise ValueError(f"{ENV}={v!r}: 0 or 1")
    return v == "1" and kind != "sim" and rig == PLATFORM


class ShadowFeed:
    """One served session's shadow: its tap on the machine, its child, and the feed thread. `live` is the session's RealLive."""

    def __init__(self, live):
        self.live = live
        self.tap = WireTap(live.session.clock)
        self.worker: Worker | None = None
        self.on = False
        self.pending = None  # the call in flight (a CallFuture), None when the feed is free
        self.sent_at = 0.0
        self.last: dict | None = None  # the child's newest block
        self.block_at = 0.0  # perf_counter of `last`
        self.error: str | None = None  # the last call's failure (the block says so)
        self.dropped_seen = 0  # the tap's drop count at the last call: a rise is a gap
        self.gap = False  # set when a call is cancelled: the next call says so
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---- the companion's lifecycle (RealLive.start / stop) ----
    def start(self) -> None:
        if self.worker is None:
            host = self.live.session.host
            cal = None if host.cal is None else np.array(host.cal, float)
            self.worker = Worker("host.shadow.engine:Shadow", self.live.rig, cal, None, qos=SHADOW_QOS)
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
        while not self._stop.wait(1.0 / HZ):
            if self.on and self.worker is not None:
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 — the block says why; the thread goes on
                    self.error = f"{type(e).__name__}: {e}"

    def tick(self) -> None:
        """One feed step: the records the tap holds, and the facts, to the child (one call at a time)."""
        if self.worker is None:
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
        info = {"theta": float(host.sync.theta or 0.0), "paused": False, "cal": None if host.cal is None else np.array(host.cal, float),
                "gap": gap, "recent": self.live.session.runner.recent(), "tap_dropped": dropped}
        self.sent_at = time.perf_counter()
        self.pending = self.worker.call("feed", recs, info)
        self.pending.add_done_callback(self._answer)

    def _answer(self, f) -> None:
        try:
            self.last, self.error = f.result(), None
            self.block_at = time.perf_counter()
        except Exception as e:  # noqa: BLE001 — a cancelled or failed call: the block says lost until the next answer
            self.error = f"{type(e).__name__}: {e}"

    # ---- what the frame and the hello say ----
    def block(self) -> dict | None:
        """frame.shadow: None while off; the child's newest block, or lost when no answer came for STALE_S."""
        if not self.on:
            return None
        if self.last is None or time.perf_counter() - self.block_at > STALE_S:
            why = "no answer from the shadow" if self.error is None else f"the shadow failed: {self.error}"
            return {"state": "lost", "why": why, "t": None}
        return self.last

    def hello(self) -> dict:
        return {"on": self.on}
