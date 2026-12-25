"""#203/#206: a Stop's admission waits neither for a write under way (StopAdmission.commit) nor for the calibration job it cancels."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from tests.livestub import live_stub, stops_for

BLOCK_S = 1.5  # a calibration write blocked this long (a disk that stalls)
_LOCK = threading.RLock()  # the writer's lock (the runner's R, an RLock as in production): commit takes it
LATENCY_MAX_S = 0.05  # the Stop's admission: under 50 ms, whatever the write does
STOPS = {
    "power stop": {"type": "power", "action": "stop"},
    "stopScript": {"type": "script", "action": "stop"},
    "E-stop": {"type": "estop"},
}


def _admit_timed(stops, msg: dict) -> float:
    t = time.monotonic()
    stops.admit(id(msg), "stop", True, msg, frozenset())
    return time.monotonic() - t


@pytest.mark.parametrize("kind", sorted(STOPS))
def test_platform_stop_is_admitted_within_50_ms_while_the_commit_write_is_blocked(kind):
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch
    release = threading.Event()
    lat: list[float] = []

    def blocked_write():
        release.wait(BLOCK_S)  # the runner's commit, the store write stalled
        return "written"

    def writer():
        stops.commit(epoch, _LOCK, blocked_write)

    th = threading.Thread(target=writer, daemon=True)
    th.start()
    time.sleep(0.05)  # the write is under way
    lat.append(_admit_timed(stops, STOPS[kind]))
    release.set()
    th.join(BLOCK_S + 1)
    assert lat[0] < LATENCY_MAX_S, f"{kind}: admission waited {lat[0] * 1000:.1f} ms behind the platform write"


def test_a_stop_cancels_the_calibration_job_after_its_run_and_holds_no_lock():
    """Round 17 #206: the Stop's run cancels the calibration jobs under way, after the machine's stop; the admission lock is free then (the
    cancel never runs under S, and the admission does not wait on it)."""
    order: list = []
    stops_box: dict = {}

    def run(msg):
        order.append("run")
        return None

    def cancel():
        order.append("cancel")
        got = stops_box["s"].lock.acquire(blocking=False)  # the admission lock is free while the job is cancelled
        order.append("S free" if got else "S held")
        if got:
            stops_box["s"].lock.release()

    from host.served.stopadmission import StopAdmission, TrimFreeze

    live = live_stub(vision=None, session=None)
    s = StopAdmission(TrimFreeze(live), run=run, answer=lambda p, m, why: None, start=lambda fn: None, cancel=cancel)
    stops_box["s"] = s
    s.tokens = 1
    s.run_stop({"type": "power", "action": "stop"})
    assert order == ["run", "cancel", "S free"], order
    assert s.tokens == 0, "the Stop's token was not given back"
