"""Round 7 P7: the stream thread keeps running when a row fails, and a dead stream thread is replaced when Live is turned on again."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast


from host.camera import visionstream
from host.camera.visionstream import VisionStream


def _stale(dead: threading.Thread) -> VisionStream:
    """A stream whose thread is  (ended): a test double, its own thread set at construction."""

    class _Stale(VisionStream):
        def __init__(self) -> None:
            super().__init__(
                reads=cast(Any, SimpleNamespace(start=lambda: None, stop=lambda: None)),
                store_path="x",
                on_row=lambda r: None,
                worker=cast(Any, None),
                fetch=lambda since, wait: {"head": 0},
            )
            self._thread = dead

    return _Stale()


def test_the_stream_thread_survives_a_failing_row_and_keeps_reading(monkeypatch):
    """A row that fails (collect raises) is said in `error` and counted; the thread goes on reading the next rows."""
    reads = SimpleNamespace(start=lambda: None, stop=lambda: None)
    calls = {"collect": 0, "fetch": 0}
    polled = threading.Event()

    def fetch(since, wait):
        calls["fetch"] += 1
        time.sleep(0.001)
        return {"head": 0} if since is None else {"gap": 0, "dets": []}

    vs = VisionStream(
        reads=cast(Any, reads), store_path="x", on_row=lambda r: None, worker=cast(Any, None), fetch=fetch
    )

    def flaky_collect():
        calls["collect"] += 1
        if calls["collect"] == 1:
            raise ValueError("a row failed (probe)")
        if calls["collect"] >= 3:
            polled.set()

    monkeypatch.setattr(visionstream, "RETRY_S", 0.001)
    vs.collect = flaky_collect
    vs.start()
    assert polled.wait(5), "the stream stopped reading after a failing row"
    assert vs.thread.is_alive(), "the stream thread died"
    assert vs.counts["errors"] == 1, "the failing row was not counted"
    vs.stop()


def test_start_replaces_a_dead_stream_thread():
    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    vs = _stale(dead)  # a thread that ended (a death no guard caught)
    vs.start()
    assert vs.thread is not dead and vs.thread.is_alive(), "start() did not replace the dead thread"
    vs.stop()


def test_live_on_restarts_a_stream_whose_thread_has_ended():
    """VisionCal.set_live(True) with a stream whose thread ended starts it again (the stream is kept, not forgotten)."""
    from host.camera.visioncal import VisionCal

    started: list[str] = []
    stream = SimpleNamespace(ended=lambda: True, start=lambda: started.append("start"))
    vc: Any = object.__new__(VisionCal)
    vc.stream, vc.on, vc.stopping = (
        stream,
        False,
        lambda: False,
    )  # (a VisionCal not stopped: set_live makes no stream after stop())
    vc.set_live(True)
    assert started == ["start"], "Live on did not restart the dead stream"
    assert vc.on is True
