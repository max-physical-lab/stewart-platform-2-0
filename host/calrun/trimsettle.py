"""A Stop's settle of a crank-rig trim ramp (#254): the zero becomes the one the machine has applied. Staged under the engine's lock
(`settle_trim`, O(1), no I/O), written by `Settle.save` after the caller released it. Split from host/calrun/calwrites.py (the writes),
whose `save_zero` it writes through; injected into the Engine by the hub (host/served/realbuild.py settle=)."""

from __future__ import annotations

import numpy as np

from host.cal.calstore import origin_of
from host.calrun import calwrites  # (its save_zero, looked up at the call: a test patches it there)
from host.cranklevel.rigengine import Engine
from host.link import calmodel


class Settle:
    """A Stop's settle of a trim ramp (#254): staged under the engine's lock by `settle_trim`, written by `save` after the caller released it."""

    def __init__(self, eng: Engine, base: calmodel.Calib, applied: np.ndarray, write: bool) -> None:
        self.eng = eng
        self.base = base
        self.applied = applied
        self.write = write

    def save(self) -> None:
        """Outside eng.lock (#254, #267): the event-log line of the settle, the store write of the applied zero, then the publish under the lock
        (O(1)). The publish is taken only when the calibration is still the one the settle wrote from; otherwise the file's zero is not adopted
        and the Stop says so (settle_error). Never raises: a failed save is recorded in `eng.settle_error` (refused after the Stop,
        Engine.settle_refusal); the memory zero settled in `settle_trim` either way (round 7 P5)."""
        if not self.write:
            return
        eng, s = self.eng, self.eng.s
        eng.log("stop: trim settled, zero", np.round(self.applied, 3).tolist())
        try:
            new = calwrites.save_zero(
                self.base,
                tuple(float(x) for x in np.radians(self.applied)),
                "stop: trim settled to the applied zero",
                s.geom,
                origin_of("stop", verb="calrun.stop"),
            )
        except Exception as e:  # noqa: BLE001 a failed save never keeps the machine moving: any error is recorded, the zero still settles in memory
            msg = f"{type(e).__name__}: {e}"
            with eng.lock:
                eng.settle_error = msg
            eng.log("stop: the trim's zero was not saved; the memory zero settles", msg)
            return
        with eng.lock:  # O(1): the calibration the file took is adopted when nothing published since the stage
            adopted = s.calib is self.base
            if adopted:
                s.calib = new
            else:
                eng.settle_error = "the calibration changed while the trim's zero was being saved: the file's zero is not the applied one"
        if not adopted:
            eng.log("stop: the trim's zero was saved over a newer calibration; not adopted", eng.settle_error)


def settle_trim(eng: Engine) -> Settle | None:
    """A Stop on the crank rig (stopScript, power stop; the caller holds the engine's lock, and the Stop's drop follows in the same section):
    the zero becomes the one the machine has applied. A trim writes its zero at once and ramps the command; the reading it holds is
    `theta = zero + command`, so the applied zero is that reading less the command now. O(1), no I/O: the memory zero settles here, and the
    store write is `Settle.save`, which the caller runs after it releases the lock, so a slow file never holds R (#254).
    Returns the settle (truthy: the Stop drove a trim ramp), or None when no trim ramp was under way. Never raises."""
    eng.settle_error = None
    r = eng.ramp_deg
    if not r or not r.get("trim"):
        return None
    applied = np.asarray(r["theta_deg"], float) - eng.c_deg
    if np.allclose(applied, eng.zero_deg, atol=1e-9):
        return Settle(eng, eng.s.calib, applied, write=False)
    eng.zero_deg = applied  # (its log line goes with the store write: Settle.save, outside R)
    return Settle(eng, eng.s.calib, applied, write=True)
