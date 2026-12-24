"""The wall's thread (host/safety/wallgate.py): the stream's walks and the slider ranges answered off the session's thread; an ended
thread said and replaced (stale replies: tests/test_stream_chain.py)."""

import numpy as np
import pytest

from host.safety.wallgate import Mailbox, WallGate, Work
from tests.built import home
from tests.waiting import first_value, wait_until


def reply(gate, kind):
    """The first `kind` reply the gate has now (None if none yet); a reply of kind error fails the test."""
    for m in gate.poll():
        if m[0] == kind:
            return m
        if m[0] == "error":
            raise AssertionError(m)
    return None


@pytest.fixture(scope="module")
def gate():
    g = WallGate(background=True)
    yield g
    g.close()
    assert g.thread is None


def _end(g):
    """Make the thread end as an engine that failed to build does: its mailbox closed from outside, its replies kept."""
    assert g.box is not None and g.thread is not None
    thread = g.thread
    g.box.close()
    thread.join(10)
    assert not thread.is_alive()


def test_a_stream_target_comes_back_certified(gate):
    gate.start(home().tolist())
    gate.stream([5, -3, 34, 2, -1, 3])
    m = first_value(lambda: reply(gate, "streamed"), 120, "a streamed reply")
    assert np.allclose(m[2], [5, -3, 34, 2, -1, 3]) and m[3] is None


def test_an_ended_thread_is_said_and_a_new_one_starts_with_the_next_stream(gate):
    _end(gate)
    msgs = gate.poll()
    assert [m[:2] for m in msgs] == [("error", "gate")] and gate.thread is None
    gate.stream([0, 0, 32, 0, 0, 0])  # no start since: dropped, no thread spawned for it
    assert gate.thread is None and gate.poll() == [] and not gate.walking  # answered: no walk comes back
    gate.start(home().tolist())
    gate.stream([0, 0, 32, 0, 0, 0])
    assert np.allclose(first_value(lambda: reply(gate, "streamed"), 120, "a streamed reply")[2], [0, 0, 32, 0, 0, 0])


def test_a_ranges_request_after_an_ended_thread_starts_a_new_one(gate):
    """Not dropped unanswered: a slider would keep its old walls' clamp for good."""
    _end(gate)
    assert [m[:2] for m in gate.poll()] == [("error", "gate")]
    gate.ranges("b", home().tolist())
    assert gate.thread is not None
    assert first_value(lambda: reply(gate, "ranges"), 300, "a ranges reply")[1] == "b"


def test_ranges_hold_the_pose_and_stop_at_the_wall(gate):
    gate.ranges("a", home().tolist())
    _, key, r = first_value(lambda: reply(gate, "ranges"), 300, "a ranges reply")
    assert key == "a" and "refused" not in r
    lo, hi = np.array(r["lo"]), np.array(r["hi"])
    assert (lo < np.array(home().tolist())).all() and (np.array(home().tolist()) < hi).all()
    assert r["why"]["lo"][3] and r["us"] > 0  # roll stops at something named


def test_a_ranges_walk_never_holds_up_a_stream_target(gate):
    """The thread walks a stream target between a ranges walk's samples: a slider's seconds never delay the stream."""
    gate.start(home().tolist())
    gate.ranges("slow", home().tolist())
    gate.stream([5, -3, 34, 2, -1, 3])
    got = {}

    def seen():
        for m in gate.poll():
            got.setdefault(m[0], m)
        return "streamed" in got and "ranges" in got

    wait_until(seen, 300, "a streamed and a ranges reply")
    assert got["streamed"][2] == pytest.approx([5, -3, 34, 2, -1, 3])


def test_the_mailbox_keeps_the_latest_target_and_one_request_a_page():
    """The session never blocks and the thread never walks a stale target: the latest stream target, the latest ranges request of each
    page, and a start dropping the targets before it."""
    b = Mailbox()
    b.put(("stream", 1, [1], 1))
    b.put(("stream", 1, [2], 2))
    b.put(("ranges", "a", [0], None))
    b.put(("ranges", "b", [0], None))
    b.put(("ranges", "a", [9], None))  # replaces a's, and goes last
    start, stream, asked, closed = b.take(wait=False)
    assert start is None and stream == ("stream", 1, [2], 2) and not closed
    assert [m[1] for m in asked] == ["b", "a"] and asked[-1][2] == [9]
    b.put(("stream", 1, [3], 3))
    b.put(("start", 2, [0]))  # a new stream: the targets before it are moot
    start, stream, asked, _ = b.take(wait=False)
    assert start == ("start", 2, [0]) and stream is None and asked == []
    b.close()
    assert b.take(wait=True)[3]


@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("what", ["start", "stream"])
def test_a_crash_says_which_stream_it_was_for(monkeypatch, what, background):
    def crash(*_):
        raise RuntimeError("engine")

    monkeypatch.setattr(Work, what, crash)
    g = WallGate(background)
    try:
        gen = g.start(home().tolist())
        g.stream(home().tolist())
        m = first_value(lambda: next((m for m in g.poll() if m[0] == "error"), None), 120, "the crash")
        assert m[:4] == ("error", what, "RuntimeError: engine", gen)
        assert what == "start" or not g.walking  # (the target is answered: no walk of it comes back)
    finally:
        g.close()


def test_a_signature_that_is_not_the_plants_refuses_every_start():
    g = WallGate(background=False, signature="not-the-motion-space")
    g.start(home().tolist())
    msgs = g.poll()
    assert [m[:2] for m in msgs] == [("error", "start")] and "motion space" in str(msgs[0][2])
