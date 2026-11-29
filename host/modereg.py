"""The one registry of the host's modes (host/live.py imports it as `MODES`; every kind's hello publishes it).

hello publishes it (`modes: [{name, label, group, summary}]`, host/report.py and host/realframe.py), the control page reads the
names from it (web/control/plan.js `modeNames`), the live session asks it which modes go about home first (`homing`), and
host/modegate.py which conditions a mode needs off the simulation (`needs`: codes of its one table, 08 §4.3). A mode is added
here and nowhere else on the host; its cards' layout is the page's `PLAN` (plan.js)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModeSpec:
    label: str  # the page's word for it
    group: str = "Manual"  # the bar's group: Auto (the host plays a ball) or Manual
    summary: str = ""  # the page's title for it
    homing: bool = False  # about home: the way there certified like a move, then the mode (host/automodes.py build)
    needs: tuple[str, ...] = ()  # host/modegate.py CODES it needs on the real machine (no `ext`: 00-R27)
    stage: str | None = None  # the real machine's ladder stage that opens it (host/ladder.py STAGES); balance is S1, S2 with a camera


_BALL = ("camera", "ball", "planner")
MODES = {"idle": ModeSpec("Idle", summary="the host holds where it is"),
         "stream": ModeSpec("Stream", summary="sliders streamed live"),
         "move": ModeSpec("Move", summary="set a target, then Go"),
         "script": ModeSpec("Script", summary="a scripted trajectory"),
         "balance": ModeSpec("Balance", "Auto", "the host keeps a ball on the plate", True, ("camera", "ball", "tilt_cap"), "S1"),
         "catch": ModeSpec("Catch", "Auto", "the host catches a dropped ball, then balances it", True, _BALL, "S3"),
         "return": ModeSpec("Return", "Auto", "the host strikes a thrown ball back to a target", True, _BALL, "S4"),
         "rally": ModeSpec("Rally", "Auto", "the host rallies a ball off a wall, strike after strike", True, _BALL, "S5")}  # tennis: `ball`


def hello_modes() -> list[dict]:
    """hello.modes: every mode, on every kind (which of them may run now: hello.readiness, host/modegate.py)."""
    return [{"name": n, "label": m.label, "group": m.group, "summary": m.summary} for n, m in MODES.items()]
