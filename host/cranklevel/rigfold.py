"""The crank-level rig's whole-turn fold of a zero (host/cranklevel/rigengine.py _tick_on calls it): Stop, relabel the whole turn through the
writer the engine was given (its persist_zero), Enable again in place; and the frame's legs block (snapshot)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import numpy as np

from host.base.refused import Refused
from host.cranklevel import stoptail

if TYPE_CHECKING:
    from host.cranklevel.rigengine import Engine

_folds: dict[int, threading.Thread] = {}  # the fold's worker per engine (wait(eng): tests and a closing session)


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction: Stop (braked, holding), relabel the whole turn (ORIGIN: nothing moves,
    host/calrun/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same. The write is the engine's
    injected `persist_zero` (the hub passes host/calrun/calwrites.py fold_zero_apply, the one route to rezero), given the rig's own theta
    as the truth; it refuses unless the machine is stopped, and then the fold fails safe and says why.

    Called on the tick under the engine's lock, so only the Stop's state runs here (O(1), #255, #270). The Stop's I/O (the G474 stop, the
    log lines) runs on the engine's stop worker after the lock is released, and the relabel waits for it, so the machine is stopped before
    the relabel writes. The relabel's file writes (the journal's locks, the store) run on a worker outside the lock, as trim's do (#230); its
    Enable is taken again under the lock, with the Stop count the fold started under, so a Stop during the fold refuses it. The tick sees the
    machine stopped meanwhile and does not fold twice."""
    start = ("fold zero of legs", legs, "zero", eng.zero_deg[legs].round(2).tolist())
    epoch = (
        None if eng.stop_epoch is None else eng.stop_epoch()
    )  # (a Stop admitted during the fold refuses the Enable below)
    after = eng.stop_state("whole turn of the zero")
    stopped = threading.Event()
    _run_stop_io(eng, lambda: (eng.log(*start), after()), stopped)
    try:
        theta = [float(x) for x in eng.th_now()]
    except Exception as e:  # noqa: BLE001 logged, and the task says the fold failed
        eng.task = f"fold failed (stopped): {e}"
        _run_stop_io(eng, lambda err=e: eng.log("fold failed:", err), threading.Event())
        return
    worker = threading.Thread(
        target=_persist, args=(eng, list(legs), theta, epoch, stopped), name="rigfold", daemon=True
    )
    _folds[id(eng)] = worker
    worker.start()


def _run_stop_io(eng: Engine, io, done: threading.Event) -> None:
    """The fold's I/O on the engine's stop worker (FIFO, behind any Stop already going out), then `done` is set: even if the I/O raised, so
    the relabel never waits forever. No worker (an engine built outside __init__): inline, as before."""

    def tail() -> None:
        try:
            io()
        finally:
            done.set()

    if eng.tails is None:
        tail()
    else:
        eng.tails.submit(tail)


def _persist(eng: Engine, legs: list[int], theta: list[float], epoch: int | None, stopped: threading.Event) -> None:
    """The fold's worker (outside the engine's lock): once the Stop's I/O has gone out (`stopped`), the relabel through the writer, then the
    Enable under the lock (after any Stop I/O still pending, which begin_enable refuses). Log lines are written off the lock."""
    if not stopped.wait(
        stoptail.TAIL_WAIT
    ):  # (#270: the machine is stopped before the relabel writes; a Stop I/O that never finishes ends the fold, stopped)
        eng.log("fold failed:", "the Stop's I/O did not finish")
        with eng.lock:
            eng.task = "fold failed (stopped): the Stop's I/O did not finish"
        _folds.pop(id(eng), None)
        return
    try:
        if eng.persist_zero is None:
            raise RuntimeError("no zero writer wired to this rig")
        eng.persist_zero(eng, legs, theta)
    except Exception as e:  # noqa: BLE001 logged, and the task says the fold failed
        eng.log("fold failed:", e)
        with eng.lock:
            eng.task = f"fold failed (stopped): {e}"
        _folds.pop(id(eng), None)
        return
    if eng.tails is not None:
        eng.tails.wait()  # (the Stop I/O's worker may still be retiring the fold's tail: begin_enable refuses while any is pending)
    eng.log("folded: zero", eng.zero_deg.round(2).tolist())
    refused: Exception | None = None
    with eng.lock:
        try:
            eng.begin_enable(epoch)
        except (
            ValueError,
            Refused,
        ) as e:  # (a Stop came during the fold: the machine stays stopped, as that Stop left it)
            refused = e
            eng.task = f"folded; enable refused: {e}"
    if refused is not None:
        eng.log("fold: enable refused:", refused)
    _folds.pop(id(eng), None)


def wait(eng: Engine, timeout: float = 10.0) -> None:
    """Wait for the engine's stop I/O and fold worker, if any run (tests; never called under the engine's lock)."""
    if eng.tails is not None:
        eng.tails.wait(timeout)
    worker = _folds.get(id(eng))
    if worker is not None:
        worker.join(timeout)


def snapshot(eng: Engine, st, r) -> dict:
    """The frame's legs block: the machine's state, the engine's task and note, the loop's timing, theta (deg) and the run."""
    m, run = eng.m, eng.run
    msg = m.msg
    lp = eng.runner.period.summary()
    return {
        "state": st.state,
        "drives": list(st.drives),
        "fault": st.fault or "",
        "task": eng.task,
        "note": eng.note,
        "current": list(eng.s.calib.current_ma),
        **lp,
        "loop_window": eng.runner.period.window(),
        "cfg_ok": bool(msg is not None and m.holds(msg.cfg)),
        "theta": [round(float(x), 2) for x in eng.theta(r)],
        "run": None
        if run is None
        else {
            "n": run.n,
            "phase": run.phase,
            "prog": run.prog,
            "dur": run.dur,
            "to": np.asarray(run.start.to).tolist(),
            "why": run.why,
            "file": run.file,
            "stat": run.stat,
        },
    }
