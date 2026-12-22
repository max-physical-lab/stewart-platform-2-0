"""The worker process (host/base/worker.py): calls in order, progress heard, a refusal is a ValueError
and anything else a RuntimeError, a call cancelled by its id only, a call held at its gate between
samples, a dead child replaced."""

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from host.base.worker import CallFuture, Worker, hang_up
from tests.waiting import holds_within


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

    uncancellable = frozenset({"add"})  # (the worker skips a queued call the cancel mark passed, except these)

    def refuse(self, call):
        raise ValueError("no")

    def fail(self, call):
        raise KeyError("k")

    def stale(self, call):
        raise RuntimeError("the table is stale")

    def die(self, call):
        os._exit(3)

    def where(self, call):
        return self.pid

    def nap(self, call, seconds):  # works without a word: a stuck call, as its waiter sees it
        time.sleep(seconds)
        return "woke"


class Slow(Echo):  # a child that takes `seconds` to build, and so reads nothing meanwhile
    def __init__(self, seconds: float):
        time.sleep(seconds)
        super().__init__(0)

    def size(self, call, data):
        return len(data)


class Flaky(Echo):  # its first build fails (the assets mid-rewrite, say), the next one stands
    def __init__(self, marker: str):
        if os.path.exists(marker):
            os.remove(marker)
            raise RuntimeError("the assets are being rewritten")
        super().__init__(0)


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
    with pytest.raises(RuntimeError, match="^the table is stale$"):  # its type is not said twice (#717)
        worker.call("stale").result(10)


def test_cancel_reaches_its_call_only(worker):
    a = worker.call("spin", 30)
    worker.cancel(a)
    b = worker.call("spin", 0.05)  # queued behind it: not cancelled
    with pytest.raises(ValueError, match="cancelled"):
        a.result(10)
    assert b.result(10) == "done"


def test_a_queued_call_the_cancel_mark_passes_is_skipped_unless_its_state_keeps_it(worker):
    a = worker.call("spin", 30)  # running
    kept = worker.call("add", 1)  # queued behind it, a call the state keeps
    skipped = worker.call("spin", 0.05)  # queued behind it, one it does not
    later = worker.call("spin", 30)  # cancelled: the mark rises past everything queued before it
    worker.cancel(later)
    with pytest.raises(ValueError, match="cancelled"):
        a.result(10)
    assert kept.result(10) == 11
    with pytest.raises(ValueError, match="cancelled before it started"):
        skipped.result(10)
    with pytest.raises(ValueError, match="cancelled before it started"):
        later.result(10)


def test_the_run_files_child_keeps_the_calls_that_write_a_runs_files():
    from host.served.runfiles import RunFiles

    assert RunFiles.uncancellable == {"make", "reindex"}


def test_the_run_files_child_makes_a_collects_file_from_the_tape(tmp_path):
    """The hub's calibration collect (#872): the real child, its method and its arguments; the file is the one an in-process read makes."""
    import numpy as np

    from host.served import runfiles
    from host.tapes import tape
    from host.tapes.runlog import Health, RunLog
    from host.tapes.tapeout import write_run

    tick = np.arange(0.05, 0.1, 0.005)
    q = np.arange(tick.size * 6, dtype=float).reshape(tick.size, 6) / 1000.0
    run = RunLog(tick, q, np.zeros_like(q), np.tile(tick[:, None], 6), tick, q, np.zeros(0), [], Health.absent())
    path = tmp_path / "t.tape.mcap"
    write_run(
        path,
        tape.header("script", channels={}, machine="emu", scale=None, hz=200.0),
        run,
        trim=None,
        loop=None,
        ended="done",
    )
    RunLog.from_tape(str(path)).save(tmp_path / "here.npz")
    try:
        got = runfiles.collect_tape(str(path), str(tmp_path / "out" / "there.npz"), False).result(120)
    finally:
        runfiles.close_runfiles()
    a, b = np.load(got["file"]), np.load(tmp_path / "here.npz")
    assert sorted(a.files) == sorted(b.files) and all(
        np.array_equal(a[k], b[k], equal_nan=a[k].dtype.kind == "f") for k in a.files
    )


def test_a_closed_gate_holds_a_call_between_samples(worker):
    samples = []
    f = worker.call("spin", 5.0, progress=lambda stage, n: samples.append(n))
    assert holds_within(lambda: samples)  # spinning (the child may still be building: no sleep guesses when)
    worker.gate.clear()
    try:
        time.sleep(0.1)  # the sample in flight lands, then it is held at its next check
        held = len(samples)
        time.sleep(0.5)
        assert not f.done() and len(samples) == held  # no sample taken while held
    finally:
        worker.gate.set()
    assert holds_within(lambda: len(samples) != held)  # it goes on when opened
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
    assert holds_within(lambda: worker.running == f.id)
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
    assert holds_within(lambda: worker.running == f.id)
    worker.restart()
    with pytest.raises(RuntimeError, match="stopped"):
        f.result(10)
    assert g.result(30) == worker.call("add", 0).result(30) + 1 and h.result(30) != pid


def test_a_failed_build_answers_one_call_and_the_next_builds_anew(tmp_path):
    marker = tmp_path / "rewriting"
    marker.touch()
    w = Worker("test_host_worker:Flaky", str(marker))
    try:
        with pytest.raises(RuntimeError, match="(?s)did not start.*being rewritten"):
            w.call("where").result(60)
        assert w.call("add", 2).result(60) == 2  # not failed for good: a new child, built
    finally:
        w.close()


def test_a_child_held_at_its_gate_ends_when_its_parent_is_gone():
    """The server killed while a way out is parked (paused): no EOF reaches a child that is not
    reading its pipe, so the gate's poll looks for its parent, and an orphan ends itself."""
    parent = subprocess.run(
        [
            sys.executable,
            "-c",
            f"""
import os, sys, time
sys.path.insert(0, {str(Path(__file__).parent)!r})
from host.base.worker import Worker
w = Worker("test_host_worker:Echo", 10)
w.call("where").result(60)  # built
w.gate.clear()
w.call("add", 1)  # held at the gate
time.sleep(0.3)
print(w.proc.pid, flush=True)
os._exit(0)  # killed: no cleanup, no close
""",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=Path(__file__).parent.parent,
    )
    pid = int(parent.stdout.split()[-1])

    def gone() -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        return False

    if holds_within(gone, 10):
        return
    os.kill(pid, 9)
    raise AssertionError("the orphaned child is still running")


def settled(samples: list, quiet: float = 0.1, timeout: float = 10.0) -> None:
    """Return once the samples have stopped: a child held at its gate takes none, so the count is unchanged over `quiet` s."""
    end = time.monotonic() + timeout
    n = len(samples)
    while True:
        time.sleep(quiet)
        if len(samples) == n:
            return
        assert time.monotonic() < end, "the samples never stopped"
        n = len(samples)


def test_the_gate_never_waits_on_a_dead_child(worker):
    """mp.Event.set() waits for every parked waiter to wake: a child killed while parked hung the
    server's event loop in it. The gate is a flag the child polls: setting it waits on nothing."""
    samples: list = []
    begun = threading.Event()

    def progress(stage, n):
        samples.append(n)
        begun.set()

    worker.gate.set()  # (open: the child serves calls; a closed gate would hold the call before its first sample)
    try:
        f = worker.call("spin", 5.0, progress=progress)
        assert begun.wait(60), "the spin call sent no progress sample"  # a hang guard only: no timing is asserted
        worker.gate.clear()  # park the child at its next sample
        settled(samples)  # held at the gate: it takes no further sample
        worker.proc.kill()
        worker.proc.join(5)
        setter = threading.Thread(target=worker.gate.set, daemon=True)
        setter.start()
        setter.join(10)  # a hang guard: set() waits on nothing, so it returns at once
        assert not setter.is_alive(), "gate.set() waited on the dead child"
    finally:
        worker.gate.set()
    with pytest.raises(RuntimeError, match="stopped"):
        f.result(10)
    assert worker.call("add", 2).result(30) == 12  # the next call respawns it: base 10 + 2


def test_a_closed_worker_refuses_a_call_and_starts_no_child(monkeypatch):
    w = Worker("test_host_worker:Echo", 10)
    proc = w.proc
    w.close()
    starts = []
    monkeypatch.setattr(w, "_start", lambda: starts.append(1))
    with pytest.raises(RuntimeError, match="closed"):
        w.call("add", 1).result(timeout=5)
    assert starts == [] and w.proc is proc  # no child spawned, none replaced


def test_a_closed_worker_does_not_restart(monkeypatch):
    w = Worker("test_host_worker:Echo", 10)
    w.close()
    starts = []
    monkeypatch.setattr(w, "_start", lambda: starts.append(1))
    with pytest.raises(RuntimeError, match="closed"):
        w.restart()
    assert starts == []


def test_a_call_that_keeps_telling_its_progress_is_waited_past_its_quiet_bound(worker):
    """#416: a walk longer than the bound is not cut while it talks (a 120 s routine's walk took 150–220 s against a 120 s limit)."""
    assert worker.call("where").result(30)  # (built: the build is not this test's silence)
    assert worker.call("spin", 1.0).answer(0.4) == "done"


def test_a_call_queued_behind_one_that_talks_hears_its_words(worker):
    """The silence is the worker's, not the call's own: a call waiting behind a long walk that talks is not cut."""
    assert worker.call("where").result(30)
    first = worker.call("spin", 1.0)
    assert worker.call("add", 1).answer(0.4) == 11 and first.result(10) == "done"


def test_a_silent_call_is_cut_at_its_quiet_bound(worker):
    assert worker.call("where").result(30)
    f = worker.call("nap", 1.0)
    t = time.monotonic()
    with pytest.raises(TimeoutError, match="said nothing for 0.3 s"):
        f.answer(0.3)
    # cut by the silence, not by the call's end: the nap is still running when the TimeoutError comes (a bound on seconds would be a speed claim,
    # and a loaded computer overshoots it); it waited at least the quiet bound
    assert time.monotonic() - t >= 0.25 and not f.done() and f.result(10) == "woke"


def test_an_answer_that_is_a_timeout_error_is_raised_at_once():
    f = CallFuture()
    f.set_exception(TimeoutError("its own"))
    quiet = 5.0
    t = time.monotonic()
    with pytest.raises(TimeoutError, match="its own"):
        f.answer(quiet)
    assert time.monotonic() - t < quiet  # (not after the quiet bound: its own error is raised, not waited out)


# ---- the lazy worker (`idle=`): no child until the first call, none after `idle` s with nothing pending ----

IDLE = (
    0.4  # s: a lazy worker's idle bound in these tests (the child's build is ~1 s: the bound is only the test's clock)
)


def _alive(w) -> bool:
    return w.proc is not None and w.proc.is_alive()


def test_a_lazy_worker_starts_no_child_until_its_first_call():
    from host.base import worker as W

    w = Worker("test_host_worker:Echo", 10, idle=IDLE)
    try:
        assert w.proc is None and w.ready is False and w.proc not in W.children()
        assert w.call("add", 1).result(60) == 11
        assert _alive(w) and W.children()[w.proc.pid] == "test_host_worker:Echo"
    finally:
        w.close()
    assert not _alive(w) and w.proc.pid not in W.children()


def test_an_eager_worker_starts_with_it_and_never_ends_for_being_idle():
    w = Worker("test_host_worker:Echo", 10)
    try:
        assert w.proc is not None and w.call("add", 1).result(60) == 11
        time.sleep(0.5)
        assert _alive(w)  # (no idle bound: it lives to close)
    finally:
        w.close()


def test_a_lazy_childs_idle_end_frees_it_and_the_next_call_starts_a_new_one():
    w = Worker("test_host_worker:Echo", 10, idle=IDLE)
    try:
        first = w.call("where").result(60)
        old = w.proc
        assert holds_within(lambda: not old.is_alive(), 60)  # ended by the idle thread, not by close
        assert w.retired and not w.closed
        again = w.call("where").result(60)
        assert again != first and w.proc is not old and w.call("add", 2).result(30) == 12
    finally:
        w.close()


def test_retire_ends_an_idle_child_at_once_and_leaves_a_busy_one():
    w = Worker("test_host_worker:Echo", 10, idle=60.0)
    try:
        assert w.call("add", 1).result(60) == 11
        old = w.proc
        busy = w.call("nap", 0.5)
        w.retire()
        assert old.is_alive() and busy.result(30) == "woke"  # a call pending: nothing ended
        w.retire()
        assert not old.is_alive()  # gone when it returns, long before the idle bound
        assert w.call("add", 2).result(60) == 12 and w.proc is not old
    finally:
        w.close()


def test_a_call_pending_keeps_the_child_whatever_the_idle_bound():
    w = Worker("test_host_worker:Echo", 10, idle=IDLE)
    try:
        pid = w.call("where").result(60)
        assert w.call("nap", 3 * IDLE).result(60) == "woke"  # silent for 3 × idle: pending, so not idle
        assert w.call("where").result(30) == pid  # (the same child: nothing ended it mid-call)
    finally:
        w.close()


def test_a_call_is_never_lost_to_a_child_that_is_ending():
    """The calls arrive about when the idle bound runs out: each is answered, by the old child or a new one, none fails or hangs."""
    w = Worker("test_host_worker:Echo", 10, idle=IDLE)
    try:
        for gap in (0.0, IDLE * 0.5, IDLE * 0.9, IDLE * 0.99, IDLE * 1.01, IDLE * 1.1, IDLE * 1.5):
            assert w.call("add", 1).result(60) == 11
            time.sleep(gap)
    finally:
        w.close()


def test_a_lazy_workers_close_before_any_call_starts_nothing():
    w = Worker("test_host_worker:Echo", 10, idle=IDLE)
    w.close()
    assert w.proc is None
    with pytest.raises(RuntimeError, match="closed"):
        w.call("add", 1).result(5)
    assert w.proc is None


def test_idle_after_is_the_breakeven_of_the_childs_build_and_never_below_its_floor():
    from host.base.worker import MIN_IDLE_S, WAIT_VS_HOLD, idle_after

    assert idle_after(10.0) == 10.0 * WAIT_VS_HOLD and idle_after(0.01) == MIN_IDLE_S


BIG = bytes(20_000_000)  # far past the pipe's buffer: the write blocks until the child reads


def test_no_caller_waits_for_a_building_childs_pipe():
    w = Worker("test_host_worker:Slow", 4.0)
    try:
        t = time.perf_counter()
        f, g = w.call("size", BIG), w.call("add", 1)
        assert time.perf_counter() - t < 2.0  # neither the large call nor the one behind it (#837)
        assert f.result(30) == len(BIG) and g.result(30) == 1  # in order, both
    finally:
        w.close()


class _Pipe:
    """A pipe's end that says whether two closed it at once."""

    def __init__(self) -> None:
        self.closing = self.overlapped = False

    def close(self) -> None:
        self.overlapped |= self.closing
        self.closing = True
        time.sleep(0.2)  # (the other one arrives meanwhile)
        self.closing = False


def test_two_that_hang_up_at_once_close_the_pipe_one_after_the_other():
    """The reader and `close` hang up together: overlapped, the second would close a handle by then given to another file."""
    pipe, writer = _Pipe(), threading.Thread(target=lambda: None)
    writer.start()
    both = [threading.Thread(target=hang_up, args=(pipe, queue.Queue(), writer)) for _ in range(2)]
    for th in both:
        th.start()
    for th in both:
        th.join(10)
    assert not pipe.overlapped


def test_close_does_not_wait_for_a_building_childs_pipe():
    w = Worker("test_host_worker:Slow", 600.0)
    f = w.call("size", BIG)
    t = time.perf_counter()
    w.close()
    assert time.perf_counter() - t < 30.0
    with pytest.raises(RuntimeError, match="stopped|gone"):
        f.result(10)
