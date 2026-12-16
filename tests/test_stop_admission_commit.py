"""Round 17 #203/#204: a Stop's admission never waits on a write (StopAdmission.commit: the Stop check, the write under the writer's own lock,
the Stop check again, rollback when a Stop came during the write), and the admission lock S is never held over any lock but V (lock order)."""

from __future__ import annotations

import random
import threading
import time
from types import SimpleNamespace

import pytest

from host.calrun import calwrites
from host.cal import calib
from tests.calfixtures import cal_file as _cal_file_fixture
from tests.livestub import live_stub, stops_for
from tests.test_calwrites import Machine, engine, verb

cal_file = _cal_file_fixture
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


@pytest.fixture
def blocked_save(monkeypatch):
    """calwrites.save_zero (the crank rig's file write) that blocks for BLOCK_S, with a hook run inside the block."""
    real = calwrites.save_zero
    state = {"hook": None}

    def blocked(base, zero, reason, geom=None, origin=None):
        if state["hook"] is not None:
            state["hook"]()
        time.sleep(BLOCK_S)
        return real(base, zero, reason, geom, origin)

    monkeypatch.setattr(calwrites, "save_zero", blocked)
    return state


@pytest.mark.parametrize("kind", sorted(STOPS))
def test_crank_stop_is_admitted_within_50_ms_while_the_trim_write_is_blocked(tmp_path, cal_file, blocked_save, kind):
    e = engine(tmp_path, Machine(), calib.load(cal_file))
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    lat: list[float] = []

    def admit_during():
        th = threading.Thread(target=lambda: lat.append(_admit_timed(stops, STOPS[kind])), daemon=True)
        th.start()
        th.join(BLOCK_S)

    blocked_save["hook"] = admit_during
    verb(calwrites.trim, e, 0, 2.0, None, stops, stops.epoch)
    assert lat, "the Stop was never admitted during the write"
    assert lat[0] < LATENCY_MAX_S, f"{kind}: admission waited {lat[0] * 1000:.1f} ms behind the calibration write"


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


def test_a_stop_admitted_during_the_write_is_linearized_after_it_and_the_write_completes():
    """Round 18 (no rollback): a Stop admitted during a write does not undo it. The write completes in full; the Stop is counted, and a write that
    checked the epoch before the Stop is the last one before the Stop's hold."""
    store: dict = {"v": "old"}
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch

    def write():
        store["v"] = "new"
        stops.admit(1, "stop", True, STOPS["power stop"], frozenset())  # a Stop admitted while the value is written
        return "new"

    assert stops.commit(epoch, _LOCK, write) == "new"
    assert store["v"] == "new", "the completed write was undone"
    assert stops.epoch == epoch + 1, "the Stop was not admitted"
    with pytest.raises(
        ValueError, match="Stop came"
    ):  # a write that starts now, with the old count, is refused before it writes
        stops.commit(epoch, _LOCK, lambda: store.update(v="later"))
    assert store["v"] == "new"


def test_a_write_with_no_stop_is_kept():
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    assert stops.commit(stops.epoch, _LOCK, lambda: "kept") == "kept"


def _stress_once(delay: float) -> str:
    """One two-step write (`a`, then `b`) with a Stop admitted `delay` s in. The invariant (round 18): the write is atomic in effect: either it
    was refused before its first step ('refused', nothing written), or both steps landed ('done'), never one of them ('torn')."""
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch
    store = {"a": 0, "b": 0}

    def admit_later():
        time.sleep(delay)
        stops.admit(1, "stop", True, STOPS["power stop"], frozenset())

    def write():
        store["a"] = 1
        time.sleep(0.003)  # the Stop lands between the two steps
        store["b"] = 1

    threading.Thread(target=admit_later, daemon=True).start()
    try:
        stops.commit(epoch, _LOCK, write)
    except ValueError:
        assert store == {"a": 0, "b": 0}, "a refused write left a step"
        return "refused"
    return "done" if store == {"a": 1, "b": 1} else "torn"


def test_no_write_is_torn_by_a_stop_in_200_iterations():
    """Stress (round 17 #203 (d), round 18): a Stop admitted at a random point during a two-step write, 200 times. No write is ever torn."""
    rng = random.Random(17)
    outcomes = [_stress_once(rng.random() * 0.002) for _ in range(200)]
    assert outcomes.count("torn") == 0, f"{outcomes.count('torn')} writes were torn by a Stop"
    assert outcomes.count("done") > 0, "no Stop landed inside a write: the stress did not exercise the window"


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


class _OwnLock:
    """A lock that knows whether the calling thread holds it (round 19 #221: commit takes the writer's lock itself)."""

    def __init__(self):
        self._l, self._owner = threading.RLock(), None

    def __enter__(self):
        self._l.acquire()
        self._owner = threading.get_ident()
        return self

    def __exit__(self, *exc):
        self._owner = None
        self._l.release()

    def owned(self) -> bool:
        return self._owner == threading.get_ident()


def test_commit_runs_the_write_under_the_writer_lock_it_is_given():
    """`commit(epoch, lock, write)` takes `lock` itself: the write runs with it held, and it is released after (no hand-held lock)."""
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    lock = _OwnLock()
    seen = []
    assert stops.commit(stops.epoch, lock, lambda: seen.append(lock.owned()) or "done") == "done"
    assert seen == [True] and not lock.owned()
