"""The one registry of the host's modes (host/live.py imports it as `MODES`; every kind's hello publishes it).

hello publishes it (`modes: [{name, label, group, summary}]`, host/report.py and host/served/realframe.py), the control page reads the
names from it (web/control/plan.js `modeNames`), the live session asks it which modes go about home first (`homing`), and
host/safety/modegate.py which conditions a mode needs off the simulation (`needs`: codes of its one table, 08 §4.3). A mode is added
here and nowhere else on the host; its cards' layout is the page's `PLAN` (plan.js)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSpec:
    label: str  # the page's word for it
    group: str = "Hold"  # Pose control's group (web/control/modeswitch.js): Hold, Streaming, Position (move, script), Auto (a control model runs; user 11-30)
    summary: str = ""  # the page's title for it
    homing: bool = False  # about home: the way there certified like a move, then the mode (host/automodes.py build)
    needs: tuple[str, ...] = ()  # host/safety/modegate.py CODES it needs on the real machine (no `ext`: 00-R27)
    stage: str | None = None  # the real machine's ladder stage that opens it (host/safety/ladder.py STAGES); balance is S1, S2 with a camera


MODES = {"idle": ModeSpec("Idle", summary="the host holds where it is"),
         "stream": ModeSpec("Stream", "Streaming", "sliders streamed live"),
         "move": ModeSpec("Move", "Position", "set a target, then Go"),
         "script": ModeSpec("Script", "Position", "a scripted trajectory"),
         "balance": ModeSpec("Balance", "Auto", "the host keeps a ball on the plate", True, ("camera", "ball", "tilt_cap"), "S1")}


def hello_modes() -> list[dict]:
    """hello.modes: every mode, on every kind (which of them may run now: hello.readiness, host/safety/modegate.py)."""
    return [{"name": n, "label": m.label, "group": m.group, "summary": m.summary} for n, m in MODES.items()]
