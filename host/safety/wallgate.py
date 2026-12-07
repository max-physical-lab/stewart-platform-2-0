"""The one wall's walks off the session's thread (host/safety/guard.py): the stream's
walks and the pages' slider ranges on the fast mesh wall (space/project.py)
cost 1–20 ms a stream target and up to seconds a ranges request, so in the
live server (`background`) a child process does them, its own engine and
platforms, at an ordinary priority below the session's (hwc.serve.qos); the
session sends and polls, never waits. The child reads the pipe only between
walks (and not while it builds its engine), so a slider at 60 Hz filled the
pipe's buffer in ~1.6 s and the session's send blocked (no frames, Stop
behind it): the child answers every message it reads ("read",), and the
gate writes the next only then (one message in the pipe at most), keeping
the rest in its outbox: the latest stream target, the latest ranges request
per page, a start (the targets of the stream before it dropped). Inline (tests, recordings) the same
work runs where it is asked and its replies are there at the next poll:
deterministic.

To the child: ("start", gen, pose) the stream's platform at pose (already
certified by the session: host/safety/guard.py start); ("stream", gen, target, seq)
(walked from where the last walk ended: the session hands the host every
streamed pose in order, so the chain is the host's);
("ranges", key, pose, box); ("close",). From it: ("streamed", gen, pose, limit, seq)
(a target the wall stops short of slides along it, space/project.py slide:
one per corner, each walked from the last; seq: the target's, so `walking`
tells a walk still under way: the pages wait for it after a drop), a stream
walk that failed ("error", "stream", message, gen, seq: the session ends the
stream, its platform no longer the host's),
("ranges", key, reply), ("error", what, message[, gen: a start's]). Only the latest stream
target is walked (a newer one replaces one waiting), before anything else;
ranges requests are walked sample by sample between them, one per key (a
page), a newer request of that key replacing its one under way. `gen` tells a reply of an earlier stream (a
start since, or a refused one) from the current one's. The child is spawned
with the gate (its engine warm before the first Stream) on the plant's
signature (a mismatch refuses every start); if it dies, the next poll says
so ("error", "gate", …) and the next start or ranges request spawns it anew. A child alive but silent for SILENT_MAX_S while it owes an
answer (an unread message, a walk or a ranges request unanswered) is hung: killed and said the same way
(a stream target with no start since is dropped, answered: no walk comes).
"""

from __future__ import annotations

import multiprocessing as mp
import time
from collections import deque
from collections.abc import Callable, Generator
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import ArrayLike, NDArray

from space.space import FAST

if TYPE_CHECKING:
    from multiprocessing.connection import PipeConnection
    from multiprocessing.process import BaseProcess

    from space.tracked_platform import Platform

Reply = tuple[object, ...]  # a wall message, its tag first (the forms listed in the docstring above)
Walk = Generator[object, None, Reply]  # a ranges walk: yields between samples, returns its reply

# The longest a live child may stay silent while it owes an answer (its read of a message in the pipe, a streamed pose, a ranges
# reply): the sum of the two longest legitimate silences. The child builds its kernels at its start (host/safety/guard.py
# Safety._warm: a fresh checkout's compile, 7.9 s + ~13 s on felix), and one walk is the slowest measured (space/project.py
# slide: 0.2–3.7 s a blocked target under load on oscar). Past it the child is hung: killed, and the session is told.
COLD_ENGINE_S = 7.9 + 13.0  # s: the kernels' compile on a fresh checkout
WALK_UNIT_S = 3.7  # s: the slowest measured stream target
SILENT_MAX_S = COLD_ENGINE_S + WALK_UNIT_S
# Before its first answered walk a child is still compiling, and a compile slows with the machine's load (a cold first walk ran past
# SILENT_MAX_S on a loaded oscar, 2026-12-02): it gets ten times the bound, so a slow compile is waited for and a hang still ends.
FIRST_ANSWER_MAX_S = 10 * SILENT_MAX_S


class Work:
    """The walks themselves, on a space.runtime engine (in the child, or inline)."""

    def __init__(self, signature: str | None = None) -> None:
        from space.runtime import Space  # lazy: defers coal/numba/scipy

        self.stream_space: Space = Space()
        self.range_space: Platform | None = None
        self.gen: object = None  # the stream under way
        got = self.stream_space.srv.signature
        self.wrong: str | None = None if signature in (None, got) else f"the wall's motion space {got} is not the plant's {signature}"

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
        from space.project import slide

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
        from space.project import ranges

        sp = self.stream_space.srv.space  # this process's engine, its own platform: no other thread here
        if self.range_space is None:
            self.range_space = sp.platform()
        t0 = time.perf_counter()
        reply = yield from ranges(sp, self.range_space, np.asarray(pose, float), None if box is None else np.asarray(box, float))
        reply["us"] = round((time.perf_counter() - t0) * 1e6)
        return "ranges", key, reply


def _serve(conn: PipeConnection[Reply, Reply], signature: str | None = None) -> None:
    try:
        work = Work(signature)
    except Exception as e:  # noqa: BLE001 said, then the child ends (the session respawns it at the next start)
        conn.send(("error", "gate", f"the wall's engine failed: {type(e).__name__}: {e}"))
        return
    stream: tuple[object, ...] | None = None
    jobs: dict[object, Walk] = {}  # key -> its ranges walk, oldest first
    while True:
        while conn.poll(0 if jobs or stream is not None else None):
            msg = conn.recv()
            conn.send(("read",))  # the gate's credit: it writes the next message now
            if msg[0] == "close":
                return
            if msg[0] == "start":
                stream = None
                _out(conn.send, _safely(lambda m=msg: work.start(*m[1:]), "start"))
            elif msg[0] == "stream":
                stream = msg[1:]
            elif msg[0] == "ranges":
                jobs.pop(msg[1], None)  # a newer request of that page replaces the one under way
                jobs[msg[1]] = work.ranges(*msg[1:])
        if stream is not None:
            pending, stream = stream, None
            _out(conn.send, _safely(lambda p=pending: work.stream(*p), "stream"))
            continue
        if jobs:
            key = next(iter(jobs))
            try:
                next(jobs[key])
            except StopIteration as e:
                conn.send(e.value)
                del jobs[key]
            except Exception as e:  # noqa: BLE001 answered, the child goes on
                conn.send(("error", f"ranges {key}", f"{type(e).__name__}: {e}"))
                del jobs[key]


def _out(send: Callable[[Reply], object], out: Reply | list[Reply] | None) -> None:
    """A reply, several (a slide's corners) or none."""
    for msg in out if isinstance(out, list) else [out] if out else []:
        send(msg)


def _safely[T](fn: Callable[[], T], what: object) -> T | tuple[str, object, str]:
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 the error is returned as this call's result
        return "error", what, f"{type(e).__name__}: {e}"


def _is_read(m: Reply) -> bool:
    return len(m) == 1 and m[0] == "read"


def _is_walk(m: Reply) -> bool:
    """A walk's reply: a streamed pose, or a stream walk's failure (the one carrying its gen and seq)."""
    return m[0] == "streamed" or m[:2] == ("error", "stream") and len(m) > 4


class WallGate:
    warned = False  # the silence before the first answer has been said (_watch): once per silence (class default: a stand-in gate has none)

    def __init__(self, background: bool, signature: str | None = None) -> None:
        self.background, self.signature, self.gen = background, signature, 0
        self.sent = self.answered = 0  # the stream targets' seq: the last sent, the last answered (this gen)
        self.conn: PipeConnection[Reply, Reply] | None = None
        self.proc: BaseProcess | None = None
        self.work: Work | None = None
        self.outbox: list[Reply] = []  # messages not written yet (background): one in the pipe at most
        self.credit = True  # the child has read the last message written
        self.ranges_out: dict[str, None] = {}  # the ranges requests written and not answered, by page
        self.quiet: float | None = None  # monotonic: the child's last message, or when it began to owe one (None: owes nothing)
        self.silent_max = SILENT_MAX_S  # s: the child may be silent this long while it owes an answer (_watch)
        self.first_max = FIRST_ANSWER_MAX_S  # s: the same, before the child's first answered walk (_watch)
        self.proven = False  # the child has answered a walk: its first walks still compile, as slow as the machine's load makes them
        self.inline: deque[Reply] = deque()
        if background:
            self._spawn()  # its engine and JIT warm before the first Stream

    def _spawn(self) -> None:
        self.outbox, self.credit, self.proven = [], True, False
        self.conn, child = mp.get_context("spawn").Pipe()
        self.proc = mp.get_context("spawn").Process(target=_serve, args=(child, self.signature), name="wall", daemon=True)
        self.proc.start()

    def _dead(self, why: str, kill: bool = False) -> None:
        """The child is gone (crashed, or hung: `kill`): said once; the next start spawns it anew. No walk of it comes back."""
        if self.proc is not None and self.proc.is_alive():
            if kill:
                self.proc.kill()  # a stopped child takes no SIGTERM until continued
            else:
                self.proc.terminate()
            self.proc.join(timeout=5)  # reaped, not left "started" for the next active_children()
        self.conn = self.proc = None
        self.outbox, self.credit, self.ranges_out, self.quiet = [], True, {}, None
        self.answered = self.sent
        self.inline.append(("error", "gate", f"the wall's process {why}: a new one at the next start"))

    def _owing(self) -> bool:
        """The child owes an answer: a message in its pipe it has not read, a stream target not walked, a ranges request not answered."""
        return not self.credit or self.walking or bool(self.ranges_out)

    def _watch(self, heard: bool) -> None:
        """A background child owing an answer and silent past `silent_max` (since its last message) is hung: killed and said."""
        if not self.background or self.proc is None:
            return
        bound = self.silent_max if self.proven else self.first_max  # (unproven: compiling, as slow as the load makes it)
        now = time.monotonic()
        if not self._owing():
            self.quiet = None
        elif heard or self.quiet is None:
            self.quiet, self.warned = now, False
        elif now - self.quiet > bound:
            self._dead(f"did not answer for {now - self.quiet:.1f} s (its bound {bound:.1f} s): killed", kill=True)
        elif not self.proven and not self.warned and now - self.quiet > self.silent_max:
            # still inside the first-answer bound: a slow compile is waited for, but a silence past the warm bound is said, not left silent
            self.warned = True  # said to the session: an error reply, which ends no stream (Safety.poll: only "gate" and a failed walk do)
            self.inline.append(
                (
                    "error",
                    "wall",
                    f"the wall's process has not answered for {now - self.quiet:.1f} s before its first walk "
                    f"(warm bound {self.silent_max:.1f} s; killed at {bound:.1f} s if it stays silent)",
                )
            )

    def _send(self, msg: Reply) -> None:
        if not self.background:
            if self.work is None:
                self.work = Work(self.signature)
            work = self.work
            if msg[0] == "ranges":
                from space.space import run  # lazy: defers coal/numba/scipy

                out = _safely(lambda: run(work.ranges(*msg[1:])), f"ranges {msg[1]}")
            elif msg[0] == "start":
                out = _safely(lambda: work.start(*msg[1:]), "start")
            else:
                out = _safely(lambda: work.stream(*msg[1:]), "stream")
            _out(self.inline.append, out)
            return
        if self.proc is None:
            if msg[0] == "stream":  # a dead child's stream had no start since: dropped (the session restarts it)
                self.answered = self.sent
                return
            self._spawn()  # a start, or a page's ranges: a new child (the sliders' walls never go stale)
        if msg[0] == "start":  # a new stream: the old one's targets and start are moot
            self.outbox = [m for m in self.outbox if m[0] not in ("start", "stream")]
        elif msg[0] == "stream":  # only the latest target is walked anyway
            self.outbox = [m for m in self.outbox if m[0] != "stream"]
        elif msg[0] == "ranges":  # a newer request of that page replaces the one waiting
            self.outbox = [m for m in self.outbox if m[:2] != ("ranges", msg[1])]
        self.outbox.append(msg)
        self._flush()

    def _flush(self) -> None:
        """The next message written, if the child has read the last."""
        if not (self.credit and self.outbox and self.conn is not None):
            return
        msg = self.outbox.pop(0)
        try:
            self.conn.send(msg)
            self.credit = False
            if msg[0] == "ranges":
                self.ranges_out[str(msg[1])] = None  # the page
        except (OSError, EOFError) as e:
            self._dead(f"ended ({type(e).__name__})")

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
        self._send(("ranges", key, np.asarray(pose, float).tolist(), None if box is None else np.asarray(box, float).tolist()))

    def poll(self) -> list[Reply]:
        """The replies that came in (streamed ones of an earlier stream dropped)."""
        out: list[Reply] = list(self.inline)
        self.inline.clear()
        heard = False
        try:
            while self.conn is not None and self.conn.poll():
                out.append(self.conn.recv())
                heard = True
        except (OSError, EOFError) as e:
            self._dead(f"ended ({type(e).__name__})")
            out.append(self.inline.pop())
        self._watch(heard)
        out.extend(self.inline)  # a hung child's error, said now
        self.inline.clear()
        mine: list[Reply] = []
        for m in out:
            if _is_read(m):
                self.credit = True
                continue
            if m[0] == "ranges":
                self.ranges_out.pop(str(m[1]), None)
            elif m[0] == "error" and str(m[1]).startswith("ranges "):  # the wall's error for a page's walk: "ranges <page>"
                self.ranges_out.pop(str(m[1])[len("ranges ") :], None)
            walk = _is_walk(m)
            if walk and m[1 if m[0] == "streamed" else 3] != self.gen:
                continue  # an earlier stream's
            if walk:
                self.proven = True
                last = m[-1]  # the walk's seq (None: none, nothing answered)
                if isinstance(last, int):
                    self.answered = max(self.answered, last)
            mine.append(m)
        self._flush()
        return mine

    def close(self) -> None:
        if self.proc is not None:
            assert self.conn is not None  # set with the process
            try:
                self.conn.send(("close",))
            except OSError:
                pass
            self.proc.join(timeout=2)
            if self.proc.is_alive():
                self.proc.terminate()
                self.proc.join(timeout=5)  # reaped, not left "started" for the next active_children()
            self.proc = self.conn = None
