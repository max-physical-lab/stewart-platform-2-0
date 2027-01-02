"""The one wall's walks off the session's thread (host/safety/guard.py): the stream's
walks and the pages' slider ranges on the fast mesh wall (space/project.py)
cost 1–20 ms a stream target and up to seconds a ranges request, so in the
live server (`background`) a thread of this process does them, on a Space of its own (a lane
of the one collider: space/runtime.py) at the session's QoS class; the
session sends and polls, never waits. The kernels hold no GIL, so the walks run beside the plant's tick; no
process, no second collider, no pipe. Inline (tests, recordings) the same
work runs where it is asked and its replies are there at the next poll:
deterministic.

To the thread: a start (gen, pose): the stream's platform at pose (already
certified by the session: host/safety/guard.py start); a stream target (gen, target, seq)
(walked from where the last walk ended: the session hands the host every
streamed pose in order, so the chain is the host's); a ranges request (key, pose, box).
From it: ("streamed", gen, pose, limit, seq)
(a target the wall stops short of slides along it, space/project.py slide:
one per corner, each walked from the last; seq: the target's, so `walking`
tells a walk still under way: the pages wait for it after a drop), a stream
walk that failed ("error", "stream", message, gen, seq: the session ends the
stream, its platform no longer the host's),
("ranges", key, reply), ("error", what, message[, gen: a start's]). Only the latest stream
target is walked (a newer one replaces one waiting), before anything else, and a start drops the targets
before it; ranges requests are walked sample by sample between them, one per key (a
page), a newer request of that key replacing its one under way. `gen` tells a reply of an earlier stream (a
start since, or a refused one) from the current one's. The thread starts with the gate (its engine lane warm before
the first Stream) on the plant's signature (a mismatch refuses every start); if it ends (its engine failed to build),
the next poll says so ("error", "gate", …) and the next start or ranges request starts it anew.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Generator

from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

from space.project import ranges, slide
from space.space import FAST

if TYPE_CHECKING:
    from space.tracked_platform import Platform

Reply = tuple[object, ...]  # a wall message, its tag first (the forms listed in the docstring above)
Walk = Generator[object, None, Reply]  # a ranges walk: yields between samples, returns its reply
JOIN_S = 5.0  # s a close waits for the thread to end (a walk in its middle ends at its next sample)
Msg = tuple[object, ...]  # what the session says to the thread (the forms listed in the docstring above)


class Work:
    """The walks themselves, on a space.runtime engine (in the child, or inline)."""

    def __init__(self, signature: str | None = None) -> None:
        from space.runtime import Space  # lazy: defers numba/scipy

        self.stream_space: Space = Space()
        self.range_space: Platform | None = None
        self.gen: object = None  # the stream under way
        got = self.stream_space.srv.signature
        self.wrong: str | None = (
            None if signature in (None, got) else f"the wall's motion space {got} is not the plant's {signature}"
        )

    def start(self, gen: object, pose: object) -> Reply | None:
        self.gen = None  # a refused start streams nothing: its targets are dropped
        if self.wrong:
            return "error", "start", self.wrong, gen
        s = self.stream_space
        s.reset()
        stop = s.check(np.asarray(pose, float), meshes=FAST)
        if stop is not None:
            return "error", "start", f"the stream's platform refused it: {stop['text']}", gen
        self.gen = gen

    def stream(self, gen: object, target: object, seq: object = None) -> list[Reply] | None:
        """-> [("streamed", gen, pose, limit, seq)]: the corners of the slide toward `target`."""
        if gen != self.gen:
            return None  # an earlier stream's target (a start since), or a refused one's
        from space.error import ERR  # lazy: defers numba

        def segment(aim: ArrayLike) -> tuple[NDArray[np.float64], str | None]:
            w = self.stream_space.segment(aim, meshes=FAST)
            return w.pose, None if w.stop is None else str(w.stop["text"])

        try:
            corners = slide(segment, np.asarray(target, float), ERR["rho"])
        except Exception as e:  # noqa: BLE001 its platform may have moved part way: the stream ends (safety.poll)
            self.gen = None
            return [("error", "stream", f"{type(e).__name__}: {e}", gen, seq)]
        return [("streamed", gen, pose.tolist(), limit, seq) for pose, limit in corners]

    def ranges(self, key: object, pose: object, box: object = None) -> Walk:
        """A generator (yields between samples) -> ("ranges", key, reply)."""
        sp = self.stream_space.sp  # the stream's Space's lane, a platform of its own: this one thread walks both
        if self.range_space is None:
            self.range_space = sp.platform()
        t0 = time.perf_counter()
        reply = yield from ranges(
            sp, self.range_space, np.asarray(pose, float), None if box is None else np.asarray(box, float)
        )
        reply["us"] = round((time.perf_counter() - t0) * 1e6)
        return "ranges", key, reply


class Mailbox:
    """What the session has said to the thread and it has not taken: the latest start, the latest stream target (a start drops it), the latest
    ranges request of each page. The session never blocks on it; the thread takes it all at once."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.start: Msg | None = None
        self.stream: Msg | None = None
        self.ranges: dict[object, Msg] = {}
        self.closed = False

    def put(self, msg: Msg) -> None:
        with self.cond:
            if msg[0] == "start":
                self.start, self.stream = msg, None  # a new stream: the old one's targets and start are moot
            elif msg[0] == "stream":
                self.stream = msg
            else:
                self.ranges.pop(msg[1], None)  # a newer request of that page replaces the one waiting (and goes last)
                self.ranges[msg[1]] = msg
            self.cond.notify()

    def close(self) -> None:
        with self.cond:
            self.closed = True
            self.cond.notify()

    def take(self, wait: bool) -> tuple[Msg | None, Msg | None, list[Msg], bool]:
        """(start, stream, ranges requests oldest first, closed): all of it; wait: until there is any."""
        with self.cond:
            while wait and not (self.start or self.stream or self.ranges or self.closed):
                self.cond.wait()
            out = self.start, self.stream, list(self.ranges.values()), self.closed
            self.start, self.stream = None, None
            self.ranges.clear()
            return out


def _serve(box: Mailbox, send: Callable[[Reply], object], signature: str | None) -> None:
    try:
        work = Work(signature)
    except Exception as e:  # noqa: BLE001 said, then the thread ends (the session starts it anew at the next start)
        send(("error", "gate", f"the wall's engine failed: {type(e).__name__}: {e}"))
        return
    jobs: dict[object, Walk] = {}  # key -> its ranges walk, oldest first
    while True:
        start, stream, asked, closed = box.take(wait=not jobs)
        if closed:
            return
        if start is not None:
            _out(send, _safely(lambda m=start: work.start(*m[1:]), "start", start[1]))
        for msg in asked:
            jobs.pop(msg[1], None)  # a newer request of that page replaces the one under way
            jobs[msg[1]] = work.ranges(*msg[1:])
        if stream is not None:
            _out(send, _safely(lambda p=stream: work.stream(*p[1:]), "stream", stream[1], stream[3]))
            continue
        if jobs:
            key = next(iter(jobs))
            try:
                next(jobs[key])
            except StopIteration as e:
                send(e.value)
                del jobs[key]
            except Exception as e:  # noqa: BLE001 answered, the thread goes on
                send(("error", f"ranges {key}", f"{type(e).__name__}: {e}"))
                del jobs[key]


def _out(send: Callable[[Reply], object], out: Reply | list[Reply] | None) -> None:
    """A reply, several (a slide's corners) or none."""
    for msg in out if isinstance(out, list) else [out] if out else []:
        send(msg)


def _safely[T](fn: Callable[[], T], what: object, *of: object) -> T | Reply:
    """`fn()`, or its exception as this call's reply; `of`: the stream it was for (a start's gen, a target's gen and seq)."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 the error is returned as this call's result
        return "error", what, f"{type(e).__name__}: {e}", *of


def _is_walk(m: Reply) -> bool:
    """A walk's reply: a streamed pose, or a stream walk's failure (the one carrying its gen and seq)."""
    return m[0] == "streamed" or m[:2] == ("error", "stream") and len(m) > 4


class WallGate:
    def __init__(self, background: bool, signature: str | None = None) -> None:
        self.background, self.signature, self.gen = background, signature, 0
        self.sent = self.answered = 0  # the stream targets' seq: the last sent, the last answered (this gen)
        self.work: Work | None = None  # inline: the walks' engine, built at the first message
        self.box: Mailbox | None = None
        self.thread: threading.Thread | None = None
        self.replies: deque[Reply] = deque()  # what the thread (or the inline work) said, not polled yet
        if background:
            self._spawn()  # its engine lane and JIT warm before the first Stream

    def _spawn(self) -> None:
        self.box = box = Mailbox()
        # the hub's own class, not a lower one: a dragged target waits for its walk (at the default class, beside other work, 1 target in 9 reached the filter)
        self.thread = threading.Thread(target=lambda: self._run(box), name="wall", daemon=True)
        self.thread.start()

    def _run(self, box: Mailbox) -> None:
        _serve(box, self.replies.append, self.signature)
        if not box.closed:  # it ended on its own: the engine failed to build
            box.close()

    def _alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _send(self, msg: Reply) -> None:
        if not self.background:
            if self.work is None:
                self.work = Work(self.signature)
            work = self.work
            if msg[0] == "ranges":
                from space.space import run  # lazy: the walk's driver

                out = _safely(lambda: run(work.ranges(*msg[1:])), f"ranges {msg[1]}")
            elif msg[0] == "start":
                out = _safely(lambda: work.start(*msg[1:]), "start", msg[1])
            else:
                out = _safely(lambda: work.stream(*msg[1:]), "stream", msg[1], msg[3])
            _out(self.replies.append, out)
            return
        if not self._alive():
            if msg[0] == "stream":  # an ended thread's stream had no start since: dropped (the session restarts it)
                self.answered = self.sent
                return
            self._spawn()  # a start, or a page's ranges: a new thread (the sliders' walls never go stale)
        assert self.box is not None
        self.box.put(msg)

    def start(self, pose: ArrayLike) -> int:
        """The stream's platform at `pose` (certified on the fast wall by the caller): a new stream."""
        self.gen += 1
        self.answered = self.sent
        self._send(("start", self.gen, np.asarray(pose, float).tolist()))
        return self.gen

    def stream(self, target: ArrayLike) -> None:
        self.sent += 1
        self._send(("stream", self.gen, np.asarray(target, float).tolist(), self.sent))

    @property
    def walking(self) -> bool:
        """A stream target sent and its walk not answered yet (only the latest is walked)."""
        return self.answered < self.sent

    def leave(self) -> None:
        """The stream is over: its replies still on the way are dropped."""
        self.gen += 1
        self.answered = self.sent

    def ranges(self, key: str, pose: ArrayLike, box: ArrayLike | None = None) -> None:
        """Per axis the interval around pose (space/project.py ranges, within box: [lo, hi]), to key later."""
        self._send(
            ("ranges", key, np.asarray(pose, float).tolist(), None if box is None else np.asarray(box, float).tolist())
        )

    def poll(self) -> list[Reply]:
        """The replies that came in (streamed ones of an earlier stream dropped); a thread that ended says so once."""
        out: list[Reply] = []
        while self.replies:
            out.append(self.replies.popleft())
        if self.background and self.thread is not None and not self._alive():
            self.thread, self.box = None, None
            self.answered = self.sent  # no walk of it comes back
            out.append(("error", "gate", "the wall's thread ended: a new one at the next start"))
        mine: list[Reply] = []
        for m in out:
            walk = _is_walk(m)
            if walk and m[1 if m[0] == "streamed" else 3] != self.gen:
                continue  # an earlier stream's
            if walk:
                last = m[-1]  # the walk's seq (None: none, nothing answered)
                if isinstance(last, int):
                    self.answered = max(self.answered, last)
            mine.append(m)
        return mine

    def close(self) -> None:
        if self.box is not None:
            self.box.close()
        if self.thread is not None:
            self.thread.join(JOIN_S)
        self.thread = self.box = None
