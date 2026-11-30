"""The live session's build (host/server.py hands it to hwc.serve.app as Config.build).

The build takes seconds: a cold one ~3–5 s on felix (the motion space, the ball's delay fit, the machine's fall), a restored
one about as long (it builds the same models, then reads the snapshot) — after every deploy or restart. A page that connects
meanwhile waits for its hello; one that asks (/ws?progress=1: the control page) is told where the build is instead of nothing:
{type: warming, step, of, name, t} (hwc.serve.warming; the steps are host/progress.py's). A restore that fails boots cold:
its steps are told anew, from the first."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import progress, report, snapshot
from .live import Live
from .shadow import plantver

WEB = Path(__file__).resolve().parent.parent / "web"


def build(keep: Path | None, emit) -> Live:
    """The session: as it was kept (host/snapshot.py), else cold. Ways out off its thread (host/safety/certify.py)."""
    rig = json.loads((WEB / "assets" / "rig.json").read_text())
    report.warm(rig)  # the frames' IK kernels load here, off the session thread
    fit = plantver.fit_from_calibration(os.environ.get("SP2_SIM_PLANT", plantver.NOMINAL))  # the sim's plant (05 P2.10): nominal unless asked
    live, h = None, None
    if keep is not None:
        progress.plan((progress.CHECK, *progress.BUILD))  # cold, unless the snapshot is this code's
        progress.step(progress.CHECK)
        h = snapshot.head(keep)
    if keep is not None and h is not None:
        progress.plan((*progress.BUILD, progress.RESTORE))
        try:
            live = Live(rig, emit, ball=h["ball"], powered=h["on"], background=True, fit=fit)
            progress.step(progress.RESTORE)
            snapshot.restore(live, keep)
            live.keep = keep
            if live.gate.paused:
                live.still = live._frame()  # what a page joining is shown
            print(f"live session restored at t {live.plant.t:.3f} s (kept {time.time() - h['saved']:.0f} s ago)",
                  flush=True)
            return live
        except Exception as e:  # not restorable: cold, as before
            print(f"live snapshot not restored ({type(e).__name__}: {e}): cold boot", flush=True)
            snapshot.discard(keep)
            if live is not None:
                live.stop()  # its motion space's sessions (no thread yet)
    if h is not None or keep is None:
        progress.plan(progress.BUILD)
    live = Live(rig, emit, background=True, fit=fit)
    live.keep = keep
    return live
