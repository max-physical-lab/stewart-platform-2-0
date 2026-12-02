"""Item 6: a hold that ends a trial returns without waiting for the trial's finish (its judge and the ladder's F_FULLFSYNC, up to ~260 ms
measured): the finish runs on its own thread, so a Stop that holds on the StopQueue thread is not delayed by the fsync. The evidence
message still comes, from that thread."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

from host.served import realmodes, reallive


def test_a_hold_that_ends_a_trial_returns_before_the_slow_ladder_write(monkeypatch):
    slow_done = threading.Event()
    emitted: list[dict] = []

    def slow_finish(tr, mt, ended, sig, kind, store, overrun):
        time.sleep(0.5)  # the Ladder's fsync, as measured on the real machine (up to ~260 ms; slowed here)
        slow_done.set()
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(realmodes, "finish", slow_finish)
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    host = SimpleNamespace(mode=None, setpoint=None, t=1.0, trim=None)
    runner = SimpleNamespace(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0)
    live: Any = object.__new__(reallive.RealLive)
    live.session = SimpleNamespace(host=host, runner=runner, mode="trial", log=SimpleNamespace(add=lambda *a, **k: None))
    live.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.meter, live.trial_mark, live.trial_sig, live.hold_tap = None, 0, "sig", None
    live.completed, live.recording, live.started_by = 0.0, None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = SimpleNamespace(holder=None)
    live._out = emitted.append
    live._stop = None
    live._finishers = []
    t0 = time.monotonic()
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.25, f"the hold waited {elapsed:.2f} s for the trial's finish"
    assert slow_done.wait(3.0), "the finish never ran"
    deadline = time.monotonic() + 2.0
    while not any(m["type"] == "trial" for m in emitted) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert any(m["type"] == "trial" for m in emitted), "the evidence message did not come from the finish thread"
