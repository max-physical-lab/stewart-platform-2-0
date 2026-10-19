"""The worker process (host/worker.py): calls in order, progress heard, a refusal is a ValueError
and anything else a RuntimeError, a call cancelled by its id only, a call held at its gate between
samples, a dead child replaced."""

import os
import time

import pytest

from host.worker import Worker


class Echo:  # the child's state: built there, from this module
    def __init__(self, base: int):
        self.base, self.pid = base, os.getpid()

    def add(self, call, x):
        call.progress("adding", 0.5)
        return self.base + x

    def spin(self, call, seconds):
        t = time.perf_counter()
        n = 0
        while time.perf_counter() - t < seconds:
            call.progress("spinning", n)  # one per sample: a test counts them
            n += 1
            if call.cancelled():
                raise ValueError("cancelled")
            time.sleep(0.01)
        return "done"

    def refuse(self, call):
        raise ValueError("no")

    def fail(self, call):
        raise KeyError("k")

    def die(self, call):
        os._exit(3)

    def where(self, call):
        return self.pid


@pytest.fixture(scope="module")
def worker():
    w = Worker("test_host_worker:Echo", 10)
    yield w
    w.close()


def test_calls_answer_in_order_with_progress(worker):
    heard = []
    assert worker.call("add", 5, progress=lambda *a: heard.append(a)).result(30) == 15
    assert heard == [("adding", 0.5)] and worker.call("where").result(10) != os.getpid()


def test_a_refusal_is_a_value_error_anything_else_a_runtime_error(worker):
    with pytest.raises(ValueError, match="no"):
        worker.call("refuse").result(10)
    with pytest.raises(RuntimeError, match="KeyError"):
        worker.call("fail").result(10)


def test_cancel_reaches_its_call_only(worker):
    a = worker.call("spin", 30)
    worker.cancel(a)
    b = worker.call("spin", 0.05)  # queued behind it: not cancelled
    with pytest.raises(ValueError, match="cancelled"):
        a.result(10)
    assert b.result(10) == "done"


def test_a_closed_gate_holds_a_call_between_samples(worker):
    samples = []
    f = worker.call("spin", 5.0, progress=lambda stage, n: samples.append(n))
    t0 = time.time()
    while not samples:  # spinning (the child may still be building: no sleep guesses when)
        assert time.time() - t0 < 30
        time.sleep(0.005)
    worker.gate.clear()
    try:
        time.sleep(0.1)  # the sample in flight lands, then it is held at its next check
        held = len(samples)
        time.sleep(0.5)
        assert not f.done() and len(samples) == held  # no sample taken while held
    finally:
        worker.gate.set()
    t0 = time.time()
    while len(samples) == held:  # it goes on when opened
        assert time.time() - t0 < 30
        time.sleep(0.005)
    worker.cancel(f)
    with pytest.raises(ValueError, match="cancelled"):
        f.result(10)


def test_a_dead_child_fails_its_call_and_the_next_starts_another(worker):
    pid = worker.call("where").result(10)
    with pytest.raises(RuntimeError, match="stopped"):
        worker.call("die").result(10)
    worker.proc.join(5)
    assert worker.call("where").result(30) != pid


def test_a_stuck_call_is_ended_by_restart_and_the_next_call_gets_a_new_child(worker):
    pid = worker.call("where").result(30)
    f = worker.call("spin", 600)  # never checks in time: stuck as far as the caller can tell
    t0 = time.time()
    while worker.running != f.id:
        assert time.time() - t0 < 30
        time.sleep(0.01)
    assert worker.waiting(f) is None  # under way: no wait to name
    worker.restart()
    with pytest.raises(RuntimeError, match="stopped"):
        f.result(10)
    g = worker.call("where")
    assert worker.waiting(g) in ("the worker is building (its collider, the space's kernels)", None)
    assert g.result(30) != pid and worker.ready


def test_restart_hands_the_calls_queued_behind_the_stuck_one_to_the_new_child(worker):
    pid = worker.call("where").result(30)
    f = worker.call("spin", 600)
    g, h = worker.call("add", 1), worker.call("where")  # queued behind it: not failed with it
    t0 = time.time()
    while worker.running != f.id:
        assert time.time() - t0 < 30
        time.sleep(0.01)
    worker.restart()
    with pytest.raises(RuntimeError, match="stopped"):
        f.result(10)
    assert g.result(30) == worker.call("add", 0).result(30) + 1 and h.result(30) != pid


def test_the_gate_never_waits_on_a_dead_child(worker):
    """mp.Event.set() waits for every parked waiter to wake: a child killed while parked hung the
    server's event loop in it. The gate is a flag the child polls: setting it waits on nothing."""
    worker.gate.clear()
    try:
        f = worker.call("spin", 0.05)
        time.sleep(0.2)  # parked at the gate
        worker.proc.kill()
        worker.proc.join(5)
        t0 = time.perf_counter()
        worker.gate.set()
        assert time.perf_counter() - t0 < 0.1
    finally:
        worker.gate.set()
    with pytest.raises(RuntimeError, match="stopped"):
        f.result(10)
    assert worker.call("add", 2).result(30) is not None  # the next call respawns it
