"""The wall's child process (host/safety/wallgate.py): the stream's walks and the slider
ranges answered off the session's thread; a dead child said and replaced
(stale replies: tests/test_stream_chain.py)."""

import os
import signal
import time
from typing import Any, cast

import numpy as np
import pytest

from host.safety.wallgate import WallGate
from tests.built import home
from tests.waiting import first_value, wait_until


def reply(gate, kind):
    """The first `kind` reply the gate has now (None if none yet); a reply of kind error fails the test."""
    for m in gate.poll():
        if m[0] == kind:
            return m
        if m[:2] == ("error", "wall"):  # the warm-bound note (a first walk slower than the test's 0.5 s bound): said, not a failure
            continue
        if m[0] == "error":
            raise AssertionError(m)
    return None


@pytest.fixture(scope="module")
def gate():
    g = WallGate(background=True)
    yield g
    g.close()
    assert g.proc is None


def test_a_stream_target_comes_back_certified(gate):
    gate.start(home().tolist())
    gate.stream([5, -3, 34, 2, -1, 3])
    m = first_value(lambda: reply(gate, "streamed"), 120, "a streamed reply")
    assert np.allclose(m[2], [5, -3, 34, 2, -1, 3]) and m[3] is None


def test_a_dead_child_is_said_and_a_new_one_starts_with_the_next_stream(gate):
    gate.proc.kill()
    gate.proc.join(timeout=5)
    msgs = gate.poll()
    assert [m[:2] for m in msgs] == [("error", "gate")] and gate.proc is None
    gate.stream([0, 0, 32, 0, 0, 0])  # no start since: dropped, no child spawned for it
    assert gate.proc is None and gate.poll() == [] and not gate.walking  # answered: no walk comes back
    gate.start(home().tolist())
    gate.stream([0, 0, 32, 0, 0, 0])
    assert np.allclose(first_value(lambda: reply(gate, "streamed"), 120, "a streamed reply")[2], [0, 0, 32, 0, 0, 0])


def test_a_ranges_request_after_a_dead_child_starts_a_new_one(gate):
    """Not dropped unanswered: a slider would keep its old walls' clamp for good."""
    gate.proc.kill()
    gate.proc.join(timeout=5)
    assert [m[:2] for m in gate.poll()] == [("error", "gate")]
    gate.ranges("b", home().tolist())
    assert gate.proc is not None
    assert first_value(lambda: reply(gate, "ranges"), 300, "a ranges reply")[1] == "b"


def test_a_child_that_stops_answering_is_killed_and_said_and_the_next_start_is_a_new_one():
    """A child alive but reading nothing (SIGSTOP) owes its read of the target: past its bound it is killed, the page is told
    (an error), the stream's walk is not waited for, and the next start spawns a new child that walks."""
    g = WallGate(background=True)
    try:
        g.silent_max = 0.5  # unproven: its cold compile (the first walk) is not judged, however slow
        g.start(home().tolist())
        wait_until(lambda: (g.poll(), g.credit)[1], 120, "the child read its start")
        g.stream(home().tolist())
        assert not g.proven
        first_value(lambda: reply(g, "streamed"), 120, "a streamed reply")  # the child is warm and idle
        assert g.proven
        child = g.proc
        assert child is not None and child.pid is not None
        pid = child.pid
        os.kill(pid, signal.SIGSTOP)
        g.stream([5, -3, 34, 2, -1, 3])
        err = first_value(lambda: next((m for m in g.poll() if m[:2] == ("error", "gate")), None), 30, "the hung child's error")
        assert err[:2] == ("error", "gate") and "did not answer" in err[2], err
        assert g.proc is None and not g.walking
        with pytest.raises(ProcessLookupError):  # reaped: no child left stopped
            os.kill(pid, 0)
        g.start(home().tolist())
        g.stream([5, -3, 34, 2, -1, 3])
        m = first_value(lambda: reply(g, "streamed"), 120, "a streamed reply from the new child")
        assert np.allclose(m[2], [5, -3, 34, 2, -1, 3])
    finally:
        g.close()


def test_ranges_hold_the_pose_and_stop_at_the_wall(gate):
    gate.ranges("a", home().tolist())
    _, key, r = first_value(lambda: reply(gate, "ranges"), 300, "a ranges reply")
    assert key == "a" and "refused" not in r
    lo, hi = np.array(r["lo"]), np.array(r["hi"])
    assert (lo < np.array(home().tolist())).all() and (np.array(home().tolist()) < hi).all()
    assert r["why"]["lo"][3] and r["us"] > 0  # roll stops at something named


class _Pipe:
    """The parent's end of a child that never reads (building its engine, or deep in a walk)."""

    def __init__(self):
        self.written, self.replies = [], []

    def send(self, msg):
        self.written.append(msg)

    def poll(self):
        return bool(self.replies)

    def recv(self):
        return self.replies.pop(0)


class _Alive:
    def is_alive(self):
        return True


def test_a_slider_never_blocks_on_a_child_that_does_not_read():
    """One message in the pipe at most (its buffer filled in ~1.6 s at 60 Hz and the session's
    send blocked): the rest wait in the outbox, only the latest target and ranges request kept."""
    g = WallGate(background=False)
    pipe = _Pipe()
    g.background, g.proc, g.conn = True, cast(Any, _Alive()), cast(Any, pipe)  # stand-ins for the child's process and pipe
    g.start(home().tolist())
    times = []
    for k in range(1000):
        t0 = time.perf_counter()
        g.stream([k, 0, 32, 0, 0, 0])
        g.ranges("a", [k, 0, 32, 0, 0, 0])
        times.append(time.perf_counter() - t0)
    # p99, not the max: one preempted call on a loaded machine is the scheduler's (the max failed 3–14 % of runs)
    assert sorted(times)[989] < 5e-2 and [m[0] for m in pipe.written] == ["start"]
    assert [m[0] for m in g.outbox] == ["stream", "ranges"] and g.outbox[0][2] == [999, 0, 32, 0, 0, 0]
    pipe.replies.append(("read",))  # the child read the start: the latest target goes next, then the ranges
    assert g.poll() == [] and pipe.written[-1][:3] == ("stream", g.gen, [999, 0, 32, 0, 0, 0])
    assert pipe.written[-1][3] == g.sent and g.walking
    pipe.replies.append(("read",))
    g.poll()
    assert pipe.written[-1][:2] == ("ranges", "a") and pipe.written[-1][2][0] == 999 and not g.outbox
    g.start(home().tolist())  # a new stream while one message is in the pipe: queued, a target before it dropped
    g.stream([1, 0, 32, 0, 0, 0])
    g.start(home().tolist())
    assert [m[0] for m in g.outbox] == ["start"] and len(pipe.written) == 3


def test_a_child_hung_before_its_first_answer_is_killed_at_the_first_answer_bound():
    """Unproven (still compiling) a child gets FIRST_ANSWER_MAX_S, not SILENT_MAX_S, and not forever: silent within the first, it
    stays; silent past it, it is killed and said."""
    from collections import deque
    from host.safety import wallgate as W

    class Proc:
        killed = False

        def is_alive(self):
            return True

        def kill(self):
            self.killed = True

        def terminate(self):
            pass

        def join(self, timeout=None):
            pass

    class Conn:  # a pipe with nothing to read
        def poll(self):
            return False

    def gate(silent_s):
        g: Any = object.__new__(W.WallGate)  # (a stand-in process and pipe: only _watch runs)
        g.background, g.proc, g.conn, g.proven = True, Proc(), Conn(), False
        g.credit, g.ranges_out, g.outbox, g.inline, g.sent, g.answered, g.gen = True, {}, [], deque(), 1, 0, 0  # a walk is owed
        g.silent_max, g.first_max = W.SILENT_MAX_S, W.FIRST_ANSWER_MAX_S
        g.quiet = time.monotonic() - silent_s
        return g

    slow = gate(W.SILENT_MAX_S + 60)  # past the warm bound, within the first-answer one: a slow compile, waited for (and said)
    assert [m[:2] for m in slow.poll()] == [("error", "wall")] and slow.conn is not None
    hung = gate(W.FIRST_ANSWER_MAX_S + 1)
    said = hung.poll()
    assert hung.conn is None and said and said[0][:2] == ("error", "gate")


def test_a_first_silence_past_the_warm_bound_is_said_to_the_session_once_and_the_child_is_waited_for():
    """Unproven, a silence past SILENT_MAX_S is said to the session (a ("error", "wall", …) reply through poll, the same owner as
    every other wall message: it ends no stream) once per silence, and the child still waited for: the kill is the first-answer
    bound's alone (test_a_child_hung_before_its_first_answer_is_killed_at_the_first_answer_bound). The session hears it at
    SILENT_MAX_S (24.6 s), not at the kill (FIRST_ANSWER_MAX_S, 246 s)."""
    from collections import deque
    from host.safety import wallgate as W

    class Proc:
        def is_alive(self):
            return True

    class Conn:
        def poll(self):
            return False

    g: Any = object.__new__(W.WallGate)  # (a stand-in process and pipe: only _watch runs)
    g.background, g.proc, g.conn, g.proven, g.warned = True, Proc(), Conn(), False, False
    g.credit, g.ranges_out, g.outbox, g.inline, g.sent, g.answered, g.gen = True, {}, [], deque(), 1, 0, 0
    g.silent_max, g.first_max = W.SILENT_MAX_S, W.FIRST_ANSWER_MAX_S
    g.quiet = time.monotonic() - (W.SILENT_MAX_S + 5)
    said = g.poll()
    assert g.conn is not None and g.warned
    assert [m[:2] for m in said] == [("error", "wall")] and "has not answered" in said[0][2], said
    assert g.poll() == []  # said once
