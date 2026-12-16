"""What the validation reads: a directory of one machine's logs, the same files from the real machine (a `Recorder` on the
live host, host/tapes/runlog.py) and from the simulated one (ident/record.py). Nothing here touches the sim stack.

  cal JSON            Cal (host/cal/calibrate.py): the zero error the host trims by (absent: none)
  servo.npz           Run of the `host.rules.excite` stream (docs/bringup.md §3)
  latency.npz         Run of the `latency.excite` stream with the markers on (§4)
  script_<name>.npz   Run of a host script (host/session/scenarios.py), `suite.scripted`, markers on (§6)
  tap.npz             Run of a hammer tap straight down on the plate centre, held at home (ident/tap.py): in the servo fit
  tap2.npz            the same at another point and size (HOLDOUT): never in the fit, the validation's independent check
  balance_<name>.npz  a Balance trial: t (s from the ball's release), est_pos (the host's ball estimate, mm), cmd (setpoint)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from core import durable
from host.cal.calibrate import Cal
from host.tapes.runlog import RunLog

SCRIPTS = (
    "heave",
    "tilt",
    "sway",
    "fast",
    "ring",
)  # host/session/scenarios.py (the ones inside the drives' limits that move all legs) and suite.EXTRA
BALANCE = {
    "offset": (60.0, -40.0),
    "offset2": (-40.0, 30.0),
    "level": (0.0, 0.0),
}  # name -> where the ball is let go (mm)
HOLDOUT = {"at": (25.0, -15.0), "impulse": 0.12}  # the hold-out tap: 29 mm off the centre, 60 % of the size
BALANCE_S = 3.0  # s of Balance after the release


class Dossier:
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True)

    def put_run(self, name: str, run: RunLog) -> None:
        run.save(self.path / f"{name}.npz")

    def run(self, name: str) -> RunLog:
        return RunLog.load(self.path / f"{name}.npz")

    def put_balance(self, name: str, log: dict) -> None:
        durable.write_file(
            self.path / f"balance_{name}.npz",
            lambda f: np.savez_compressed(f, t=log["t"], est_pos=log["est_pos"], cmd=log["cmd"]),
        )

    def balance(self, name: str) -> dict:
        d = np.load(self.path / f"balance_{name}.npz")
        return {"t": d["t"], "pos": d["est_pos"], "cmd": d["cmd"]}

    def put_cal(self, cal: Cal | None) -> None:
        if cal is not None:
            cal.save(self.path / "cal.json")

    def cal(self) -> Cal | None:
        f = self.path / "cal.json"
        return Cal.load(f) if f.exists() else None
