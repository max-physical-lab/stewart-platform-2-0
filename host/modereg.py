"""The one registry of the host's modes (host/live.py imports it as `MODES`).

hello publishes it (host/report.py `modes: [{name, label}]`), the control page reads the names from it (web/control/plan.js
`modeNames`), and the live session asks it which modes go about home first (`homing`). The readiness gate (host/modegate.py)
asks it what a mode needs on a real machine: the ladder stage that opens it (`stage`, host/ladder.py STAGES), whether it takes
frames (`camera`), the calibration steps its tier wants (`needs`: ident/calfile.py STEPS), and which balls it takes (`balls`).
A mode is added here and nowhere else on the host; the page's buttons, titles and groups are its own.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSpec:
    label: str  # the page's word for it
    homing: bool = False  # about home: the way there certified like a move, then the mode (host/automodes.py build)
    stage: str | None = None  # real machine: the ladder stage that opens it (None: not a ball mode). balance is S1, or S2 with a camera
    camera: bool = False  # takes frames: a stalled camera holds it
    needs: frozenset[str] = frozenset()  # calibration steps its tier wants (must be ident/calfile.py STEPS)
    balls: frozenset[str] | None = None  # None: any ball


MODES = {"idle": ModeSpec("Idle"), "stream": ModeSpec("Stream"), "move": ModeSpec("Move"), "script": ModeSpec("Script"),
         "balance": ModeSpec("Balance", True, "S1"),
         "catch": ModeSpec("Catch", True, "S3", True, frozenset({"level-final", "latency", "camera"}), frozenset({"golf", "pingpong"})),
         "return": ModeSpec("Return", True, "S4", True, frozenset({"level-final", "latency", "camera", "ball"})),
         "rally": ModeSpec("Rally", True, "S5", True, frozenset({"level-final", "latency", "camera", "rally"}), frozenset({"tennis"}))}

# the readiness gate's missing[].code list (08 §4.3): the only codes a hint may name
CODES = ("rig", "rig_mismatch", "rig_unstamped", "signoff", "power", "pose", "lease", "busy", "step", "camera", "ball",
         "tilt_cap", "ladder", "planner", "stage_max", "lag")
