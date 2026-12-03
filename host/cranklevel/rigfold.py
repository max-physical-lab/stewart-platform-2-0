"""The crank-level rig's whole-turn fold of a zero (host/cranklevel/rigengine.py _tick_on calls it): Stop, relabel the whole turn through the
writer the engine was given (its persist_zero), Enable again in place; and the frame's legs block (snapshot)."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

import numpy as np

from host.base.refused import Refused

if TYPE_CHECKING:
    from host.cranklevel.rigengine import Engine

_folds: dict[int, threading.Thread] = {}  # the fold's worker per engine (wait(eng): tests and a closing session)


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction: Stop (braked, holding), relabel the whole turn (ORIGIN: nothing moves,
    host/calrun/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same. The write is the engine's
    injected `persist_zero` (the hub passes host/calrun/calwrites.py fold_zero_apply, the one route to rezero), given the rig's own theta
    as the truth; it refuses unless the machine is stopped, and then the fold fails safe and says why.

    Called on the tick under the engine's lock, so only the Stop runs here (O(1), #255). The relabel's file writes (the journal's locks, the
    store) run on a worker outside the lock, as trim's do (#230); its Enable is taken again under the lock, with the Stop count the fold
    started under, so a Stop during the fold refuses it. The tick sees the machine stopped meanwhile and does not fold twice."""
    eng.log("fold zero of legs", legs, "zero", eng.zero_deg[legs].round(2).tolist())
    epoch = None if eng.stop_epoch is None else eng.stop_epoch()  # (a Stop admitted during the fold refuses the Enable below)
    eng.do_stop("whole turn of the zero")
    try:
        theta = [float(x) for x in eng.th_now()]
    except Exception as e:  # noqa: BLE001 logged, and the task says the fold failed
        eng.log("fold failed:", e)
        eng.task = f"fold failed (stopped): {e}"
        return
    worker = threading.Thread(target=_persist, args=(eng, list(legs), theta, epoch), name="rigfold", daemon=True)
    _folds[id(eng)] = worker
    worker.start()


def _persist(eng: Engine, legs: list[int], theta: list[float], epoch: int | None) -> None:
    """The fold's worker (outside the engine's lock): the relabel through the writer, then the Enable under the lock."""
    try:
        if eng.persist_zero is None:
            raise RuntimeError("no zero writer wired to this rig")
        eng.persist_zero(eng, legs, theta)
    except Exception as e:  # noqa: BLE001 logged, and the task says the fold failed
        with eng.lock:
            eng.log("fold failed:", e)
            eng.task = f"fold failed (stopped): {e}"
        _folds.pop(id(eng), None)
        return
    with eng.lock:
        eng.log("folded: zero", eng.zero_deg.round(2).tolist())
        try:
            eng.begin_enable(epoch)
        except (ValueError, Refused) as e:  # (a Stop came during the fold: the machine stays stopped, as that Stop left it)
            eng.log("fold: enable refused:", e)
            eng.task = f"folded; enable refused: {e}"
    _folds.pop(id(eng), None)


def wait(eng: Engine, timeout: float = 10.0) -> None:
    """Wait for the engine's fold worker, if one runs (tests; never called under the engine's lock)."""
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
        "run": None if run is None else {"n": run.n, "phase": run.phase, "prog": run.prog, "dur": run.dur, "to": np.asarray(run.start.to).tolist(), "why": run.why, "file": run.file, "stat": run.stat},
    }
