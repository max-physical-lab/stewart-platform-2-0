"""A persistent child process for work the live session must not share a GIL with on its own threads: the vision judge
(host/camera/visionwork.py), the simulation runs (host/session/simulate.py), and the pages' heat field (host/tools/inspect.py:
the heat field's GIL hold was measured on oscar 12-10 (beside the live tick on a thread its p99.9 went from 0.2 to 16 ms; a report alone
0.7 ms). That was before the one collider (2026-12-07): its mesh kernels are nogil numba (space/nbjit.py), so the hold is not re-measured
and the reason stands as measured, not as current. In a process of its own it shares nothing with the session but a core. The child is spawned (no fork of the server's
threads), builds its state once (`factory(*args)`, e.g. its own Safety and
collider, the numba kernels compiled: host/safety/guard.py), and serves calls one
at a time, in order, at a QoS class below the live threads' (hwc.serve.qos),
so on a loaded machine the live twin keeps its share. A second busy process
still costs the plant some speed (cores, clocks, memory shared), so `qos` is
the caller's to choose: host/safety/certify.py measured it.

    w = Worker("host.camera.visionwork:VisionWork", rig, idle=IDLE_S)
    f = w.call("<method>", *args, progress=lambda stage, fraction: ...)
    f.result()       # concurrent.futures.Future: the method's return, or its
                     # ValueError (a refusal), or RuntimeError (anything else)
    w.cancel(f)      # the call's `cancelled()` turns true (checked between samples)
    w.retire()       # a lazy worker's child ended now, if nothing is pending
    w.close()

`Worker(factory, *args, idle=s)` is a lazy worker, the one lifecycle of every worker that must not cost memory while nobody asks (the inspect
child ~295 MB, oscar 12-10, and the vision judge child ~148 MB, felix 12-07: host/tools/inspect.py, host/camera/visionwork.py): no child until the first call, and the child
ends once it has no call pending and said nothing for `idle` s; the next call starts a new one (its build costs seconds again: `idle_after`
says how long to keep it for that cost). The server's side decides when to end it (under the lock a call is sent under), so a call is never
sent to a child that is ending. Without `idle` the child starts with the worker and lives until `close()`.

The child calls `getattr(state, name)(call, *args)`; `call.cancelled()` and
`call.progress(stage, fraction)` reach the caller (progress on the reader
thread, `progress` must be quick). `CallFuture.answer(quiet_s)` waits while the
child keeps talking (a stuck child is one silent for quiet_s). A child that died fails its pending calls
and the next call starts a new one (its build costs seconds again); one whose
build failed answers the first call with why and ends, so the next call
builds anew (a build that failed once, the assets mid-rewrite say, is not
every later call's failure until the server restarts). `gate`
(a Flag, set: open) holds the child before each call and, closed mid-call,
at the call's next `cancelled()`: a paused session's walk costs no CPU until
it is opened (tests hold calls with it too). It is a shared value the child
polls, not an mp.Event: Event.set() waits for every parked child to wake,
with no timeout, and the server sets it on its event loop (a child killed
while parked hung the loop for good); a child held by it whose parent is gone
(the server killed: no EOF reaches a child that is not reading) ends itself.
Until a call starts, `waiting(f)`
says what it waits for: the child's build (at the default QoS class: a cold
deploy compiles the space's kernels, at utility on a loaded felix that took
minutes; its calls run at `qos`), a pause, or the call before it (a cancelled
one stops at its next sample; a call cancelled before it starts is skipped (except a method its state lists in `uncancellable`)).
"""

from __future__ import annotations

import importlib
import itertools
import multiprocessing as mp
import os
import queue
import threading
import time
import traceback
import weakref
from concurrent.futures import Future
from multiprocessing.reduction import ForkingPickler
from typing import Any, Protocol, runtime_checkable

from hwc.serve.qos import set_class

from core.procpool import parent_gone

DEFAULT = 0x15  # QOS_CLASS_DEFAULT (macOS macOS's QoS header), below the live threads' 0x21
UTILITY = 0x11  # QOS_CLASS_UTILITY: below DEFAULT; on Apple silicon it takes the efficiency cores first
POLL = 0.02  # s between a held child's looks at its gate
WAIT_VS_HOLD = 60.0  # s of a held child that one second of an operator's wait is worth (idle_after)
MIN_IDLE_S = 30.0  # s: no child ends sooner than this after its last word (a restart this soon after an end is a thrash, whatever its build costs)
LIVE: weakref.WeakSet[Worker] = weakref.WeakSet()  # the workers of this process (`children`)


def idle_after(start_s: float) -> float:
    """How long a lazy worker's child is kept after its last word: the ski-rental break-even. Ending it saves the memory it holds each second;
    keeping it saves the wait of a new child's build, `start_s` (measured: the first call's latency on a cold child). The wait is the
    operator's, and a second of it is worth WAIT_VS_HOLD s of a held child (about one minute of half a gigabyte on a 16 GB Mac: cheap against
    a stall at a slider release), so the child is kept for `WAIT_VS_HOLD * start_s`, at least MIN_IDLE_S. An operator who comes back inside
    it never waits; one who stays away longer than that has paid for the memory he left held no more than twice what an ideal choice would."""
    return max(MIN_IDLE_S, WAIT_VS_HOLD * start_s)


def children() -> dict[int, str]:
    """The live children of this process's workers: pid -> factory (host/tools/footprint.py names each process by it)."""
    return {
        w.proc.pid: w.factory for w in list(LIVE) if w.proc is not None and w.proc.pid is not None and w.proc.is_alive()
    }


class CallFuture(Future[Any]):
    """A call's Future, tagged with its id (`Worker.call`), and when its worker last said a word while it was pending (`heard`)."""

    id: int

    def __init__(self) -> None:
        super().__init__()
        self.heard = (
            time.monotonic()
        )  # the worker's last word (a build ready, a start, a progress or an answer of any call) while this one waits

    def answer(self, quiet_s: float) -> Any:
        """Its result, waited for while its worker keeps talking: TimeoutError once the worker said nothing for `quiet_s` s (stuck in this call,
        or in the one it waits behind). A walk that reports its progress is not cut for being long (#416: a 120 s routine's walk took 150 s on
        felix and 220 s on oscar, loaded); a stuck one is, `quiet_s` after its last word."""
        while True:
            left = self.heard + quiet_s - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"the worker said nothing for {quiet_s:g} s")
            try:
                return self.result(left)
            except TimeoutError:
                if self.done():  # (its own answer was a TimeoutError)
                    raise


class Flag:
    """An Event the parent never waits on: set/clear write a shared byte, the child polls it."""

    def __init__(self, ctx):
        self.v = ctx.RawValue("b", 1)
        self.parent = os.getpid()  # the child's parent: gone, a held child ends (wait)

    def set(self) -> None:
        self.v.value = 1

    def clear(self) -> None:
        self.v.value = 0

    def is_set(self) -> bool:
        return bool(self.v.value)

    def wait(self) -> None:
        """In the child: until set; if its parent is gone meanwhile (re-parented), the child ends."""
        while not self.v.value:
            if parent_gone(self.parent):
                raise SystemExit("the worker's parent is gone")
            time.sleep(POLL)


class Worker:
    running: int | None  # the id of the call its child runs (None: none)
    ready: bool  # the child is built
    proc: Any  # the child's Process (None: none started yet, a lazy worker's)
    conn: Any  # the pipe to it
    writer: threading.Thread  # the one thread that writes to it (`_write`)

    def __init__(self, factory: str, *args, qos: int = DEFAULT, idle: float | None = None):
        """`idle`: seconds a lazy worker's child is kept with no call pending and no word (`idle_after`); None: the child starts now and lives
        until `close()`."""
        self.factory = factory
        self.args = args
        self.qos = qos
        self.idle = idle
        self.ctx = mp.get_context("spawn")
        self.ids = itertools.count(1)
        self.lock = threading.Lock()  # the table of calls, and the order of what is sent
        self.cv = threading.Condition(self.lock)  # the idle thread's wait: a call, an answer, a start, a close
        self.calls: dict[int, tuple] = {}  # id -> (future, progress, the conn it went to)
        self.sent: dict[int, Any] = {}  # id -> the call as pickled: resent to a restarted child
        self.gate = Flag(self.ctx)
        self.closed = (
            False  # close() ended the worker: a call after it fails, it does not start a child nobody would close
        )
        self.proc, self.conn = None, None
        self.outbox: queue.SimpleQueue = queue.SimpleQueue()  # what the child's writer sends, in order (`_write`)
        self.cancelled = self.ctx.Value("q", 0)  # the id of the call cancelled last
        self.ready, self.running, self.ended = False, None, False
        self.retired = False  # the idle thread ended the child: the next call starts another
        self.touched = time.monotonic()  # the last call or word of the child (the idle thread's clock)
        LIVE.add(self)
        if idle is None:
            with self.lock:
                self._start()
        else:
            threading.Thread(target=self._idle_loop, name="worker idle", daemon=True).start()

    def waiting(self, f: CallFuture) -> str | None:
        """Why call `f` has not started (None: it has, or is done)."""
        if f.done() or self.running == f.id:
            return None
        if not self.ready:
            return "the worker is building (its collider, the space's kernels)"
        if not self.gate.is_set():
            return "paused"
        return "after the call before it" if self.running is not None else "queued"

    def _start(self) -> None:
        self.conn, child = self.ctx.Pipe()
        self.cancelled = self.ctx.Value("q", 0)  # the id of the call cancelled last
        self.ready, self.running = False, None  # the child built; the call it runs (its id)
        self.ended, self.retired = (
            False,
            False,
        )  # the child said it ends (its build failed), or the idle thread ended it: the next call starts another
        self.touched = time.monotonic()
        self.proc = self.ctx.Process(
            target=_serve,
            args=(child, self.factory, self.args, self.cancelled, self.gate, self.qos),
            name=f"worker {self.factory}",
            daemon=True,
        )
        self.proc.start()
        child.close()
        self.outbox = queue.SimpleQueue()
        self.writer = threading.Thread(
            target=self._write, args=(self.conn, self.outbox), name="worker writer", daemon=True
        )
        self.writer.start()
        self.reader = threading.Thread(
            target=self._read, args=(self.conn, self.outbox, self.writer), name="worker reader", daemon=True
        )
        self.reader.start()
        self.cv.notify_all()

    def call(self, name: str, *args, progress=None) -> CallFuture:
        f = CallFuture()
        i = next(self.ids)
        data = ForkingPickler.dumps((i, name, args))
        with self.lock:
            if self.closed:
                f.set_exception(RuntimeError("the worker is closed"))
                return f
            if self.ended or self.retired or self.proc is None or not self.proc.is_alive():
                self._start()
            self.touched = time.monotonic()
            f.id = i
            self.calls[i] = (f, progress, self.conn)  # the child it went to: failed with it
            self.sent[i] = data
            self.outbox.put((i, data))
        return f

    def _write(self, conn, outbox) -> None:
        """The one writer of `conn`: a write larger than the pipe's buffer blocks until the child reads, and a child still building does not, so no
        caller writes (#837). None in `outbox`: the child is gone."""
        while (item := outbox.get()) is not None:
            i, data = item
            try:
                conn.send_bytes(data)
            except (OSError, EOFError) as e:
                with self.lock:
                    f, _, c = self.calls.get(i, (None, None, None))
                    if (
                        f is None or c is not conn
                    ):  # already failed by the reader, sent on to a new child, or the word to end
                        continue
                    self.calls.pop(i)
                    self.sent.pop(i)
                f.set_exception(RuntimeError(f"the worker is gone: {e}"))

    def cancel(self, f: CallFuture) -> None:
        with self.cancelled.get_lock():
            self.cancelled.value = max(self.cancelled.value, f.id)

    def _read(self, conn, outbox, writer) -> None:
        while True:
            try:
                kind, i, value = conn.recv()
            except (EOFError, OSError):
                break
            if kind in ("ready", "start"):
                with self.lock:
                    self._heard(conn)
                    if conn is self.conn:  # an old child's, read after a new one started: not the new one's state
                        self.ready, self.running = True, (i if kind == "start" else self.running)
                continue
            with self.lock:
                self._heard(conn)
                f, progress, _ = self.calls.get(i, (None, None, None))
                if kind == "ended" and conn is self.conn:
                    self.ended = True
                if kind != "progress":
                    self.calls.pop(i, None)
                    self.sent.pop(i, None)
                    if self.running == i:
                        self.running = None
                    self.cv.notify_all()  # (the idle thread: no call pending now)
            if f is None:
                continue
            if kind == "progress":
                if progress is not None:
                    progress(*value)
            elif kind == "ok":
                f.set_result(value)
            else:
                f.set_exception(ValueError(value) if kind == "refused" else RuntimeError(value))
        with self.lock:  # the child is gone: what was sent to it is failed (a new one serves only its own)
            gone = [i for i, c in self.calls.items() if c[2] is conn]
            pending = [self.calls.pop(i)[0] for i in gone]
            for i in gone:
                self.sent.pop(i, None)
            if conn is self.conn:
                self.running, self.ready = None, False
            self.cv.notify_all()
        for f in pending:
            f.set_exception(RuntimeError("the worker stopped"))
        hang_up(conn, outbox, writer)  # (this reader's: the child is gone, or ended by close() or the idle thread)

    def _heard(self, conn) -> None:
        """A word from `conn`'s child: the calls pending on it heard it (CallFuture.answer), and the idle clock restarts. Under the lock."""
        now = time.monotonic()
        if conn is self.conn:
            self.touched = now
        for f, _, c in self.calls.values():
            if c is conn:
                f.heard = now

    def restart(self) -> None:
        """End a child stuck in a call (that call fails: "the worker stopped"); the calls queued
        behind it go to a new child, in order."""
        with self.lock:
            if self.closed:  # (a closed worker starts no child: nobody would close it)
                raise RuntimeError("the worker is closed")
            proc, stuck = self.proc, self.running
            if proc.is_alive():
                proc.terminate()
                proc.join(5)
            self._start()
            for i in sorted(self.calls):
                f, progress, _ = self.calls[i]
                if i == stuck or f.done():
                    continue
                self.calls[i] = (f, progress, self.conn)
                f.heard = time.monotonic()  # (a new child: its silence is counted from now, not the stuck one's)
                self.outbox.put((i, self.sent[i]))

    def _idle_loop(self) -> None:
        """A lazy worker's thread: ends the child once it has no call pending and said nothing for `idle` s (`retired`: the next call starts
        another). It decides under the lock calls are sent under, so no call goes to a child that is ending."""
        assert self.idle is not None
        while True:
            with self.cv:
                while True:
                    if self.closed:
                        return
                    if self.proc is None or self.retired or self.calls:
                        self.cv.wait()
                        continue
                    left = self.touched + self.idle - time.monotonic()
                    if left > 0:
                        self.cv.wait(left)
                        continue
                    self.retired = True
                    proc, outbox = self.proc, self.outbox
                    break
            self._end(proc, outbox)

    def _end(self, proc, outbox) -> None:
        """The child told to end, then ended (outside the lock: a join waits seconds)."""
        outbox.put((None, ForkingPickler.dumps(None)))
        proc.join(5)
        if proc.is_alive():
            proc.terminate()
            proc.join(5)

    def retire(self) -> None:
        """A lazy worker's child ended now unless a call is pending: its memory is back when this returns (#621). The next call starts another."""
        with self.cv:
            if self.proc is None or self.closed or self.calls:
                return
            self.retired = True
            proc, outbox = self.proc, self.outbox
        self._end(proc, outbox)

    def close(self) -> None:
        with self.cv:
            self.closed = True
            proc, conn = self.proc, self.conn
            self.cv.notify_all()
        self.gate.set()
        with self.cancelled.get_lock():
            self.cancelled.value = 2**62
        if proc is None:
            return
        self._end(proc, self.outbox)  # (closed: no call or restart starts another child now)
        hang_up(conn, self.outbox, self.writer)


_CLOSING = threading.Lock()  # one closer at a time (hang_up)


def hang_up(conn, outbox, writer) -> None:
    """Close `conn` once its writer has left: closed under a write, the rest of it would go to a closed or reused handle. The reader and `close`
    both hang up: Connection.close is safe to repeat but not to overlap, where the second would close a handle already given to another file."""
    outbox.put(None)
    writer.join(5)  # its child is gone, so a write in progress fails at once
    with _CLOSING:
        conn.close()


NOT_STARTED = "cancelled before it started"  # the refusal of a call the cancel mark (an id high-water mark: Worker.cancel) passed while it queued


class _Call:
    def __init__(self, conn, i: int, cancelled, gate):
        self.conn = conn
        self.i = i
        self._cancelled = cancelled
        self.gate = gate
        self.last = None

    def cancelled(self) -> bool:
        self.gate.wait()  # closed: held here, between samples
        return self._cancelled.value >= self.i

    def progress(self, stage: str, fraction: float | None) -> None:
        now = (stage, None if fraction is None else round(100 * fraction))  # (an unmeasured stage: its name only, once)
        if now != self.last:  # a few dozen a call, not one a sample
            self.last = now
            self.conn.send(("progress", self.i, (stage, fraction)))


@runtime_checkable
class KeepsCalls(Protocol):
    """A hosted state that names the methods a cancel mark must not skip while they queue (a recording's files: host/served/certjobs.py
    Walks). A state without it keeps none."""

    uncancellable: frozenset[str]


def _serve(conn, factory: str, args, cancelled, gate, qos: int) -> None:
    module, name = factory.split(":")
    try:
        state = getattr(importlib.import_module(module), name)(*args)  # at the default class: someone may wait
    except Exception:  # noqa: BLE001 the first call is told why there is no worker; the next starts anew
        why = traceback.format_exc(limit=3)
        if (msg := _recv(conn)) is not None:
            conn.send(("ended", msg[0], f"the worker did not start: {why}"))
        return
    keep = state.uncancellable if isinstance(state, KeepsCalls) else frozenset()
    set_class(qos)
    conn.send(("ready", 0, None))
    while (msg := _recv(conn)) is not None:
        i, method, a = msg
        gate.wait()
        # cancelled while it waited: not started at all (a state names the methods whose work must not be lost, e.g. a recording's files)
        if cancelled.value >= i and method not in keep:
            conn.send(("refused", i, NOT_STARTED))
            continue
        conn.send(("start", i, None))
        call = _Call(conn, i, cancelled, gate)
        try:
            conn.send(("ok", i, getattr(state, method)(call, *a)))
        except ValueError as e:
            conn.send(("refused", i, str(e)))
        except Exception as e:  # noqa: BLE001 the call fails, the worker serves on
            # (the caller raises RuntimeError with these words: that type is not said twice)
            conn.send(("failed", i, str(e) if type(e) is RuntimeError else f"{type(e).__name__}: {e}"))


def _recv(conn):
    try:
        return conn.recv()
    except (EOFError, OSError):
        return None
