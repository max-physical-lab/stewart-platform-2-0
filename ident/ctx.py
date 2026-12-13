"""What a bring-up step is given: the directory (calibration JSON beside `runs/`, which IS the validation's dossier,
ident/dossier.py), the mode, the rig, and in `--sim` the hidden truth.

`--sim`: a step first RECORDS the simulated machine into `runs/` (the same files a `Recorder` leaves on the real host), then
ANALYSES them. `--real`: the recording is the human's (or, later, host/machine/realmachine.py's); the step analyses what is in `runs/`
and, if a file is missing, says exactly what to record (`need`). The analysis never knows which it got.
"""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from core import procpool
from host.cal.calfile import CalFile, NeedsData
from space.cores import workers
from .truth import Truth
from core.rig import rig_of


@dataclass
class Ctx:
    dir: Path
    mode: str  # "sim" | "real"
    cal: CalFile
    truth: Truth | None = None
    _rig: dict | None = None
    _pool: ProcessPoolExecutor | None = None

    @property
    def runs(self) -> Path:
        p = self.dir / "runs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def path(self, name: str) -> Path:
        return self.runs / name

    def need(self, name: str, recipe: str) -> Path:
        """The recorded file `name`, or NeedsData saying how to make it."""
        p = self.path(name)
        if not p.exists():
            raise NeedsData(f"missing {p}\n{recipe}")
        return p

    @property
    def rig(self) -> dict:
        rig = self._rig
        if rig is None:
            rig = self._rig = rig_of()
        return rig

    @property
    def ik(self):
        from kin.crank import CrankIK  # lazy: defers numba

        return CrankIK(self.rig)

    @property
    def camera(self):
        from hw.camera import Camera  # lazy: defers numba

        return Camera(self.rig)

    @property
    def zero(self) -> np.ndarray | None:
        """The host's trim so far (`zero` from the zero step), or None before any."""
        z = self.cal.get("zero")
        return None if z is None else np.asarray(z, float)

    @property
    def world(self):
        if self.truth is None:
            raise NeedsData("this recording is the real machine's: --sim has the hidden truth, --real has files")
        return self.truth.world

    @property
    def pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            self._pool = procpool.pool(workers())
        return self._pool

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None
