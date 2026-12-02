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
from tests.livestub import stops_for
from tests.test_calwrites import Machine, engine, verb

cal_file = _cal_file_fixture
BLOCK_S = 1.5  # a calibration write blocked this long (a disk that stalls)
LATENCY_MAX_S = 0.05  # the Stop's admission: under 50 ms, whatever the write does
STOPS = {"power stop": {"type": "power", "action": "stop"}, "stopScript": {"type": "script", "action": "stop"}, "E-stop": {"type": "estop"}}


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
        stops.commit(epoch, blocked_write, lambda _: None)

    th = threading.Thread(target=writer, daemon=True)
    th.start()
    time.sleep(0.05)  # the write is under way
    lat.append(_admit_timed(stops, STOPS[kind]))
    release.set()
    th.join(BLOCK_S + 1)
    assert lat[0] < LATENCY_MAX_S, f"{kind}: admission waited {lat[0] * 1000:.1f} ms behind the platform write"


def test_a_stop_admitted_during_the_write_rolls_it_back_and_the_value_is_not_kept():
    store: dict = {"v": "old"}
    rolled: list = []
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch

    def write():
        store["v"] = "new"
        stops.admit(1, "stop", True, STOPS["power stop"], frozenset())  # a Stop admitted while the value is written

        return "new"

    def rollback(done):
        rolled.append(done)
        store["v"] = "old"

    with pytest.raises(ValueError, match="rolled back"):
        stops.commit(epoch, write, rollback)
    assert rolled == ["new"], "the rollback did not run once with the written value"
    assert store["v"] == "old", "the voided value is in the store"


def test_a_write_with_no_stop_is_kept_and_not_rolled_back():
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    rolled: list = []
    assert stops.commit(stops.epoch, lambda: "kept", lambda _: rolled.append(1)) == "kept"
    assert rolled == []


def _stress_once(delay: float) -> str:
    """One commit with a Stop admitted `delay` s into its write: 'rolled' (the Stop came during it), 'kept' (no Stop before the write's end),
    or 'leak' (the value kept although a Stop was admitted before the write's end: the bug this guards against)."""
    stops = stops_for(SimpleNamespace(vision=None, session=None))
    epoch = stops.epoch
    store = {"v": "old"}
    admitted = threading.Event()

    def admit_later():
        time.sleep(delay)
        stops.admit(1, "stop", True, STOPS["power stop"], frozenset())
        admitted.set()

    def write():
        store["v"] = "new"
        threading.Thread(target=admit_later, daemon=True).start()
        time.sleep(0.003)  # the write runs long enough for the Stop to land inside it
        return admitted.is_set()  # (a Stop admitted before the write's end)

    def rollback(_):
        store["v"] = "old"

    try:
        before = stops.commit(epoch, write, rollback)
    except ValueError:
        assert store["v"] == "old", "a rolled-back write left its value in the store"
        return "rolled"
    assert store["v"] == "new"
    return "leak" if before else "kept"


def test_no_stop_after_a_committed_write_in_200_iterations():
    """Stress (round 17 #203 (d)): a Stop admitted at a random point during the write. A write that returned its value (not rolled back) must
    not have had a Stop admitted before its second check: the leak this guards against is a Stop-after-commit value kept as committed."""
    rng = random.Random(17)
    outcomes = [_stress_once(rng.random() * 0.002) for _ in range(200)]
    assert outcomes.count("leak") == 0, f"{outcomes.count('leak')} writes kept their value although a Stop was admitted during them"
    assert outcomes.count("rolled") > 0, "no Stop landed inside a write: the stress did not exercise the rollback"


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

    live = SimpleNamespace(vision=None, session=None)
    s = StopAdmission(TrimFreeze(live), run=run, answer=lambda p, m, why: None, start=lambda fn: None, cancel=cancel)
    stops_box["s"] = s
    s.tokens = 1
    s.run_stop({"type": "power", "action": "stop"})
    assert order == ["run", "cancel", "S free"], order
    assert s.tokens == 0, "the Stop's token was not given back"
