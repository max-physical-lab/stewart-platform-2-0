"""The one registry of the host's modes (every kind's hello publishes it).

hello publishes it (`modes: [{name, label, group, summary}]`, host/served/realframe.py), the control page reads the
names from it (web/control/plan.js `modeNames`), the session asks it which modes go about home first (`homing`), and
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
    stage: str | None = None  # the real machine's ladder stage that opens it (host/safety/ladder.py stage_of); balance is S1, S2 with a camera
    runs: bool = False  # the real host runs it today, on the S0 rules (host/safety/modegate.py missing: no ladder, no trial)
    tilt: bool = False  # it has a tilt cap: the twin's Balance cone (host/safety/modegate.py missing)
    trial: bool = False  # a real trial: bounded, with its own evidence (host/served/realmodes.py start)


MODES = {"idle": ModeSpec("Idle", summary="the host holds where it is", runs=True),
         "stream": ModeSpec("Stream", "Streaming", "sliders streamed live", runs=True),
         "move": ModeSpec("Move", "Position", "set a target, then Go", runs=True),
         "script": ModeSpec("Script", "Position", "a scripted trajectory", runs=True),
         "balance": ModeSpec("Balance", "Auto", "the host keeps a ball on the plate", True, ("camera", "ball", "tilt_cap"), "S1",
                             tilt=True, trial=True)}
RUNS = tuple(n for n, m in MODES.items() if m.runs)  # what the real host runs today (Stream, the wall's: host/streamverb.py)
TILT_MODES = tuple(n for n, m in MODES.items() if m.tilt)  # the modes with a tilt cap
TRIAL_MODES = tuple(n for n, m in MODES.items() if m.trial)  # the real trials (catch, return and rally wait for their stages: P5.7)


def hello_modes() -> list[dict]:
    """hello.modes: every mode, on every kind (which of them may run now: hello.readiness, host/safety/modegate.py)."""
    return [{"name": n, "label": m.label, "group": m.group, "summary": m.summary} for n, m in MODES.items()]
