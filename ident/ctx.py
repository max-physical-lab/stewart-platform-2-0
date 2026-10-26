"""What a bring-up step is given: the directory (calibration.json beside `runs/`, which IS the validation's dossier,
ident/dossier.py), the mode, the rig, and in `--sim` the hidden truth.

`--sim`: a step first RECORDS the simulated machine into `runs/` (the same files a `Recorder` leaves on the real host), then
ANALYSES them. `--real`: the recording is the human's (or, later, host/realmachine.py's); the step analyses what is in `runs/`
and, if a file is missing, says exactly what to record (`need`). The analysis never knows which it got.
"""

from __future__ import annotations

import json
import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .calfile import CalFile, NeedsData
from .truth import Truth


@dataclass
class Ctx:
    dir: Path
    mode: str  # "sim" | "real"
    cal: CalFile
    truth: Truth | None = None
    opts: dict = field(default_factory=dict)  # per-step command-line options (--confirm, --wall-distance, ...)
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
            from balance.plant import ASSETS
            rig = self._rig = json.loads((ASSETS / "rig.json").read_text())
        return rig

    @property
    def ik(self):
        from balance.kin import CrankIK
        return CrankIK(self.rig)

    @property
    def camera(self):
        from balance.camera import Camera
        return Camera(self.rig)

    @property
    def zero(self) -> np.ndarray | None:
        """The host's trim so far (homing_offsets from level), or None before any."""
        z = self.cal.get("homing_offsets")
        return None if z is None else np.asarray(z, float)

    @property
    def world(self):
        if self.truth is None:
            raise NeedsData("this recording is the real machine's: --sim has the hidden truth, --real has files")
        return self.truth.world

    @property
    def pool(self) -> ProcessPoolExecutor:
        if self._pool is None:
            self._pool = ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn"))
        return self._pool

    def close(self) -> None:
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None
