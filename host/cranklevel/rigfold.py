"""The crank-level rig's whole-turn fold of a zero (host/cranklevel/rigengine.py _tick_on calls it): Stop, relabel the whole turn through the
writer the engine was given (its persist_zero), Enable again in place; and the frame's legs block (snapshot)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from host.base.refused import Refused

if TYPE_CHECKING:
    from host.cranklevel.rigengine import Engine


def fold_zero(eng: Engine, legs: list[int]) -> None:
    """A zero beyond half a turn is a whole turn plus a fraction: Stop (braked, holding), relabel the whole turn (ORIGIN: nothing moves,
    host/calrun/rezero.py), save, Enable again in place. The leg is what it was: its theta is the same. The write is the engine's
    injected `persist_zero` (the hub passes host/calrun/calwrites.py fold_zero_apply, the one route to rezero), given the rig's own theta
    as the truth; it refuses unless the machine is stopped, and then the fold fails safe and says why."""
    eng.log("fold zero of legs", legs, "zero", eng.zero_deg[legs].round(2).tolist())
    epoch = None if eng.stop_epoch is None else eng.stop_epoch()  # (a Stop admitted during the fold refuses the Enable below)
    eng.do_stop("whole turn of the zero")
    try:
        if eng.persist_zero is None:
            raise RuntimeError("no zero writer wired to this rig")
        eng.persist_zero(eng, legs, [float(x) for x in eng.th_now()])
    except Exception as e:  # noqa: BLE001 logged, and the task says the fold failed
        eng.log("fold failed:", e)
        eng.task = f"fold failed (stopped): {e}"
        return
    eng.log("folded: zero", eng.zero_deg.round(2).tolist())
    try:
        eng.begin_enable(epoch)
    except (ValueError, Refused) as e:  # (a Stop came during the fold: the machine stays stopped, as that Stop left it)
        eng.log("fold: enable refused:", e)
        eng.task = f"folded; enable refused: {e}"


def snapshot(eng: Engine, st, r) -> dict:
    """The frame's legs block: the machine's state, the engine's task and note, the loop's timing, theta (deg) and the run."""
    m, run = eng.m, eng.run
    msg = m.msg
    lp = eng.runner.period.summary()
    return {"state": st.state, "drives": list(st.drives), "fault": st.fault or "", "task": eng.task, "note": eng.note,
                 "current": list(eng.s.calib.current_ma), **lp, "loop_window": eng.runner.period.window(),
                 "cfg_ok": bool(msg is not None and m.holds(msg.cfg)),
                 "theta": [round(float(x), 2) for x in eng.theta(r)],
                 "run": None if run is None else {"n": run.n, "phase": run.phase, "prog": run.prog, "dur": run.dur,
                                                  "to": np.asarray(run.start.to).tolist(), "why": run.why, "file": run.file, "stat": run.stat}}
