"""The state and the I/O of an engine's Stop and release (#267, #269, #270, #274). Each state change is O(1) and is made under the engine's
lock R; its I/O (the G474 stop or release, the run's end line, the STOP line) runs after R is released: a tick's Stop on the engine's stop
worker (host/cranklevel/stoptail.py, FIFO), a verb's or the board record's release through `run_after_lock`, which waits for it outside R
and raises its error to the caller. The functions take the engine; host/cranklevel/rigengine.py keeps the methods the verbs call."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from host.cranklevel import stoptail
from host.tapes import tapestat as runstat

Tail = Callable[[], None]  # a state's I/O, run after the engine's lock is released


def nothing() -> None:
    """A Stop or release with no I/O to run after the lock."""


def run_end_state(eng, phase: str, why: str = "") -> Tail:
    """The run's end: its state under the lock (run.end, O(1): the file's writer takes the end line from a queue). Returns the I/O for the caller
    to run after the lock is released: the event-log line and the stat's thread (#267). Nothing to run: `nothing`."""
    run = eng.run
    if run is None or not run.end(phase, why, eng.clock.now(), loop=eng.runner.period.window()):
        return nothing
    fields = dict(phase=phase, why=why, prog=run.prog, file=run.file, tape_error=run.tape_error)

    def after() -> None:
        eng.s.log.add("run", **fields)
        if run.file:  # the delay and the error after it: off the tick (the fit is ~0.1 s of numpy)
            threading.Thread(target=run_stat, args=(eng, run), daemon=True).start()

    return after


def run_stat(eng, run: Any) -> None:
    """runstat.stat of the run's ticks -> run.stat, one {"kind": "stat"} line at the end of its file (which this finishes)."""
    res = None
    try:
        res = runstat.stat([b[0] for b in run.buf], [b[1] for b in run.buf], [b[2] for b in run.buf])
        run.stat = res
    except Exception as e:  # noqa: BLE001 logged, and kept in the run's stat
        run.stat = {"error": repr(e)}  # not "slow": a run whose stat failed was not measured (#1382)
        eng.log("run stat failed:", repr(e))
    finally:
        run.settle(stat=res)


def script_stop_state(eng, why: str) -> tuple[bool, Tail]:
    """stopScript's state under the lock, O(1): whatever drives the legs stops where it is, and the legs hold at the command they have reached
    (no drive is told stop, no power action): a run ends `stopped`, a move's ramp and a stream are dropped (the tick sends the last command
    again). Returns (whether anything drove, the I/O to run after the lock is released: the run's end line, #267). False: nothing did."""
    drove, after = False, nothing
    if eng.run_live():
        after = run_end_state(eng, "stopped", why)
        drove = True
    if eng.ramp_deg is not None:
        eng.ramp_deg, eng.task = None, "stopped: " + why
        drove = True
    if eng.stream_rad is not None:
        eng.stream_rad = None
        drove = True
    return drove, after


def request_stop(eng, why: str) -> None:
    """The power stop's bypass (item 5): the G474 is told to stop at once, WITHOUT the engine's lock, so a zero being taken (rezero: its
    status reads, settles and writes hold the lock for seconds) does not delay the stop. The engine's own state follows under the lock
    (stop_state; its I/O sends the stop again after the lock: the G474 takes a second one harmlessly). The link serializes its own requests."""
    try:
        eng.m.power("stop")
    except Exception as e:  # noqa: BLE001 a refused stop is logged; the locked stop_state follows and says the same
        eng.log("stop request refused:", why, e)


def stop_state(eng, why: str) -> Tail:
    """A power Stop's engine state, under the lock: O(1), no I/O (#267). Returns the Stop's I/O for the caller to run after it releases the
    lock: the G474 stop (request_stop sent the first ahead of the lock; this one is the fallback), then the run's end line and the STOP line.
    The state is set first, so from here the tick sends only this hold (`_tick_on`: a pending stop holds its command), never a setpoint."""
    end = run_end_state(eng, "aborted", why)
    eng.stream_rad = None  # a stop ends a stream
    eng.held_deg, eng.c_deg, eng.ramp_deg, eng.enabling, eng.rebased = eng.c_deg, None, None, None, eng.rebased + 1
    eng.task = "stopped: " + why

    def after() -> None:
        try:
            eng.m.power("stop")
        except Exception as e:  # noqa: BLE001 a refused stop is logged; the state is set either way
            eng.log("stop refused:", e)
        end()
        eng.log("STOP:", why)

    return after


def stop_after_lock(eng, why: str) -> None:
    """A stop taken under the lock, its I/O (the G474 stop, the log lines) run by the stop worker after the lock is released (#269 the tick's,
    #270 the fold's and the board record's). The tick sends its held command meanwhile; the fold waits on its I/O (rigfold.fold_zero)."""
    after = stop_state(eng, why)
    if eng.tails is None:  # no worker (an engine built without a session, in a test): the I/O runs here
        after()
    else:
        eng.tails.submit(after)


def release_state(eng) -> Tail:
    """A release's state under the lock, O(1) (#274): the run's end (`aborted`, release) and the command dropped, the task `releasing`, and
    `release_pending` set. Until its I/O has gone out the tick sends the legs' reads and no command (rigengine._tick_on), and an Enable is refused
    (begin_enable). Returns the I/O: the run's end line, then the G474 release, which the caller runs with `run_after_lock`; a refusal of the
    G474 raises to that caller, as the release always did."""
    end = run_end_state(eng, "aborted", "release")
    eng.ramp_deg, eng.c_deg, eng.rebased = (
        None,
        None,
        eng.rebased + 1,
    )  # (the next ticks send the reads: a step, not an acceleration)
    eng.task = "releasing"
    eng.release_pending = True

    def after() -> None:
        try:
            end()
            eng.m.power("release")
        finally:
            with eng.lock:
                eng.release_pending = False

    return after


def run_after_lock(eng, tail: Tail) -> None:
    """A state's I/O for a caller that waits for it, outside the lock: on the engine's stop worker, in order after the Stops' I/O already queued
    (a release never passes a stop's G474 stop), and the I/O's own error is raised here. With no worker (an engine built without a session): inline."""
    if eng.tails is None:
        tail()
        return
    box: list[BaseException] = []
    done = threading.Event()

    def job() -> None:
        try:
            tail()
        except BaseException as e:  # noqa: BLE001 handed to the caller below, which raises it
            box.append(e)
        finally:
            done.set()

    eng.tails.submit(job)
    if not done.wait(
        stoptail.TAIL_WAIT
    ):  # (a tail that blocks must not hang this caller, nor every release and enable behind it: the machine stays as it is)
        raise TimeoutError(
            f"the stop worker's I/O did not finish in {stoptail.TAIL_WAIT:.0f} s: not waited for (the machine is as it was left)"
        )
    if box:
        raise box[0]
