"""The one wall's walks off the session's thread (host/safety.py): the stream's
walks and the pages' slider ranges on the fast mesh wall (space/project.py)
cost 1–20 ms a stream target and up to seconds a ranges request, so in the
live server (`background`) a child process does them, its own engine and
platforms, at an ordinary priority below the session's (host/qos.py); the
session sends and polls, never waits. Inline (tests, recordings) the same
work runs where it is asked and its replies are there at the next poll:
deterministic.

To the child: ("start", gen, pose) the stream's platform at pose (already
certified by the session: host/safety.py start); ("stream", gen, target);
("ranges", key, pose, box); ("close",). From it: ("streamed", gen, pose, limit),
("ranges", key, reply), ("error", what, message). Only the latest stream
target is walked (a newer one replaces one waiting), before anything else;
ranges requests are walked sample by sample between them, one per key (a
page), a newer request of that key replacing its one under way. `gen` tells a reply of an earlier stream (a
start since) from the current one's.
"""

from __future__ import annotations

import multiprocessing as mp
import time
from collections import deque

import numpy as np

from space.space import FAST


class Work:
    """The walks themselves, on a twin.space engine (in the child, or inline)."""

    def __init__(self):
        from twin.space import Space
        self.stream_space, self.range_space = Space(), None
        self.gen = None

    def start(self, gen, pose):
        s = self.stream_space
        s.reset()
        stop = s.check(pose, meshes=FAST)
        self.gen = gen
        return None if stop is None else ("error", "start", f"the stream's platform refused it: {stop['text']}")

    def stream(self, gen, target):
        if gen != self.gen:
            return None  # an earlier stream's target: a start since
        w = self.stream_space.segment(target, meshes=FAST)
        return "streamed", gen, w.pose, None if w.stop is None else w.stop["text"]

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


def _serve(conn) -> None:
    work, stream, jobs = Work(), None, {}  # jobs: key -> its ranges walk, oldest first
    while True:
        while conn.poll(0 if jobs or stream is not None else None):
            msg = conn.recv()
            if msg[0] == "close":
                return
            if msg[0] == "start":
                stream = None
                out = work.start(*msg[1:])
                if out:
                    conn.send(out)
            elif msg[0] == "stream":
                stream = msg[1:]
            elif msg[0] == "ranges":
                jobs.pop(msg[1], None)  # a newer request of that page replaces the one under way
                jobs[msg[1]] = work.ranges(*msg[1:])
        if stream is not None:
            out, stream = _safely(lambda s=stream: work.stream(*s), "stream"), None
            if out:
                conn.send(out)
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


def _safely(fn, what):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return "error", what, f"{type(e).__name__}: {e}"


class Gate:
    def __init__(self, background: bool):
        self.background, self.gen = background, 0
        self.conn = self.proc = self.work = None
        self.inline: deque = deque()

    def _send(self, msg) -> None:
        if not self.background:
            if self.work is None:
                self.work = Work()
            if msg[0] == "ranges":
                from space.space import run
                out = _safely(lambda: run(self.work.ranges(*msg[1:])), f"ranges {msg[1]}")
            else:
                out = _safely(lambda: getattr(self.work, msg[0])(*msg[1:]), msg[0])
            if out:
                self.inline.append(out)
            return
        if self.proc is None:
            self.conn, child = mp.get_context("spawn").Pipe()
            self.proc = mp.get_context("spawn").Process(target=_serve, args=(child,), name="wall", daemon=True)
            self.proc.start()
        self.conn.send(msg)

    def start(self, pose) -> int:
        """The stream's platform at `pose` (certified on the fast wall by the caller): a new stream."""
        self.gen += 1
        self._send(("start", self.gen, np.asarray(pose, float).tolist()))
        return self.gen

    def stream(self, target) -> None:
        self._send(("stream", self.gen, np.asarray(target, float).tolist()))

    def ranges(self, key, pose, box=None) -> None:
        """Per axis the interval around pose (space/project.py ranges, within box: [lo, hi]), to key later."""
        self._send(("ranges", key, np.asarray(pose, float).tolist(), None if box is None else np.asarray(box, float).tolist()))

    def poll(self) -> list:
        """The replies that came in (streamed ones of an earlier stream dropped)."""
        out = list(self.inline)
        self.inline.clear()
        while self.conn is not None and self.conn.poll():
            out.append(self.conn.recv())
        return [m for m in out if m[0] != "streamed" or m[1] == self.gen]

    def close(self) -> None:
        if self.proc is not None:
            try:
                self.conn.send(("close",))
            except (OSError, BrokenPipeError):
                pass
            self.proc.join(timeout=2)
            if self.proc.is_alive():
                self.proc.terminate()
            self.proc = self.conn = None
