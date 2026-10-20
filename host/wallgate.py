"""The one wall's walks off the session's thread (host/safety.py): the stream's
walks and the pages' slider ranges on the fast mesh wall (space/project.py)
cost 1–20 ms a stream target and up to seconds a ranges request, so in the
live server (`background`) a child process does them, its own engine and
platforms, at an ordinary priority below the session's (host/qos.py); the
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
certified by the session: host/safety.py start); ("stream", gen, target, seq)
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
so ("error", "gate", …) and the next start or ranges request spawns it anew
(a stream target with no start since is dropped, answered: no walk comes).
"""

from __future__ import annotations

import multiprocessing as mp
import time
from collections import deque

import numpy as np

from space.space import FAST


class Work:
    """The walks themselves, on a twin.space engine (in the child, or inline)."""

    def __init__(self, signature=None):
        from twin.space import Space
        self.stream_space, self.range_space = Space(), None
        self.gen = None  # the stream under way
        got = self.stream_space.srv.signature
        self.wrong = None if signature in (None, got) else f"the wall's motion space {got} is not the plant's {signature}"

    def start(self, gen, pose):
        self.gen = None  # a refused start streams nothing: its targets are dropped
        if self.wrong:
            return "error", "start", self.wrong, gen
        s = self.stream_space
        s.reset()
        stop = s.check(pose, meshes=FAST)
        if stop is not None:
            return "error", "start", f"the stream's platform refused it: {stop['text']}", gen
        self.gen = gen

    def stream(self, gen, target, seq=None):
        """-> [("streamed", gen, pose, limit, seq)]: the corners of the slide toward `target`."""
        if gen != self.gen:
            return None  # an earlier stream's target (a start since), or a refused one's
        from space.error import ERR
        from space.project import slide

        def segment(aim):
            w = self.stream_space.segment(aim, meshes=FAST)
            return w.pose, None if w.stop is None else w.stop["text"]
        try:
            corners = slide(segment, target, ERR["rho"])
        except Exception as e:  # noqa: BLE001 — its platform may have moved part way: the stream ends (safety.poll)
            self.gen = None
            return [("error", "stream", f"{type(e).__name__}: {e}", gen, seq)]
        return [("streamed", gen, pose.tolist(), limit, seq) for pose, limit in corners]

    def ranges(self, key, pose, box=None):
        """A generator (yields between samples) -> ("ranges", key, reply)."""
        from space.project import ranges
        sp = self.stream_space.srv.space  # this process's engine, its own platform: no other thread here
        if self.range_space is None:
            self.range_space = sp.platform()
        t0 = time.perf_counter()
        reply = yield from ranges(sp, self.range_space, pose, None if box is None else np.asarray(box, float))
        reply["us"] = round((time.perf_counter() - t0) * 1e6)
        return "ranges", key, reply


def _serve(conn, signature=None) -> None:
    try:
        work = Work(signature)
    except Exception as e:  # noqa: BLE001 — said, then the child ends (the session respawns it at the next start)
        conn.send(("error", "gate", f"the wall's engine failed: {type(e).__name__}: {e}"))
        return
    stream, jobs = None, {}  # jobs: key -> its ranges walk, oldest first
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
            out, stream = _safely(lambda s=stream: work.stream(*s), "stream"), None
            _out(conn.send, out)
            continue
        if jobs:
            key = next(iter(jobs))
            try:
                next(jobs[key])
            except StopIteration as e:
                conn.send(e.value)
                del jobs[key]
            except Exception as e:  # noqa: BLE001 — answered, the child goes on
                conn.send(("error", f"ranges {key}", f"{type(e).__name__}: {e}"))
                del jobs[key]


def _out(send, out) -> None:
    """A reply, several (a slide's corners) or none."""
    for msg in out if isinstance(out, list) else [out] if out else []:
        send(msg)


def _safely(fn, what):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return "error", what, f"{type(e).__name__}: {e}"


class WallGate:
    def __init__(self, background: bool, signature: str | None = None):
        self.background, self.signature, self.gen = background, signature, 0
        self.sent = self.answered = 0  # the stream targets' seq: the last sent, the last answered (this gen)
        self.conn = self.proc = self.work = None
        self.outbox: list = []  # messages not written yet (background): one in the pipe at most
        self.credit = True  # the child has read the last message written
        self.inline: deque = deque()
        if background:
            self._spawn()  # its engine and JIT warm before the first Stream

    def _spawn(self) -> None:
        self.outbox, self.credit = [], True
        self.conn, child = mp.get_context("spawn").Pipe()
        self.proc = mp.get_context("spawn").Process(target=_serve, args=(child, self.signature), name="wall",
                                                    daemon=True)
        self.proc.start()

    def _dead(self, e) -> None:
        """The child is gone (crashed, killed): said once; the next start spawns it anew."""
        if self.proc is not None and self.proc.is_alive():
            self.proc.terminate()
        self.conn = self.proc = None
        self.outbox, self.credit = [], True
        self.inline.append(("error", "gate", f"the wall's process ended ({type(e).__name__}): a new one at the next start"))

    def _send(self, msg) -> None:
        if not self.background:
            if self.work is None:
                self.work = Work(self.signature)
            work = self.work
            if msg[0] == "ranges":
                from space.space import run
                out = _safely(lambda: run(work.ranges(*msg[1:])), f"ranges {msg[1]}")
            else:
                out = _safely(lambda: getattr(work, msg[0])(*msg[1:]), msg[0])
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
        try:
            self.conn.send(self.outbox.pop(0))
            self.credit = False
        except (OSError, EOFError) as e:
            self._dead(e)

    def start(self, pose) -> int:
        """The stream's platform at `pose` (certified on the fast wall by the caller): a new stream."""
        self.gen += 1
        self.answered = self.sent
        self._send(("start", self.gen, np.asarray(pose, float).tolist()))
        return self.gen

    def stream(self, target) -> None:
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

    def ranges(self, key, pose, box=None) -> None:
        """Per axis the interval around pose (space/project.py ranges, within box: [lo, hi]), to key later."""
        self._send(("ranges", key, np.asarray(pose, float).tolist(), None if box is None else np.asarray(box, float).tolist()))

    def poll(self) -> list:
        """The replies that came in (streamed ones of an earlier stream dropped)."""
        out = list(self.inline)
        self.inline.clear()
        try:
            while self.conn is not None and self.conn.poll():
                out.append(self.conn.recv())
        except (OSError, EOFError) as e:
            self._dead(e)
            out.append(self.inline.pop())
            self.answered = self.sent  # no walk comes back from a dead child
        mine = []
        for m in out:
            if m == ("read",):
                self.credit = True
                continue
            walk = m[0] == "streamed" or m[:2] == ("error", "stream") and len(m) > 4
            if walk and m[1 if m[0] == "streamed" else 3] != self.gen:
                continue  # an earlier stream's
            if walk:
                self.answered = max(self.answered, m[-1] or 0)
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
