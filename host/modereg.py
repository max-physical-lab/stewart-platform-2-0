"""The one registry of the host's modes (host/live.py imports it as `MODES`).

hello publishes it (host/report.py `modes: [{name, label}]`), the control page reads it (web/control/plan.js `modeNames`),
and the live session asks it which modes go about home first (`homing`). A mode is added here and nowhere else on the host;
the page learns it from the next hello."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSpec:
    label: str  # the page's word for it
    homing: bool = False  # about home: the way there certified like a move, then the mode (host/automodes.py build)


MODES = {"idle": ModeSpec("Idle"), "stream": ModeSpec("Stream"), "move": ModeSpec("Move"), "script": ModeSpec("Script"),
         "balance": ModeSpec("Balance", True), "catch": ModeSpec("Catch", True), "return": ModeSpec("Return", True),
         "rally": ModeSpec("Rally", True)}
