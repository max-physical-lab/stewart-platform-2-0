"""The lamp's wanted level (#1781). The G474's lamp (PE3, host/machine/light.py) is at 0 after every G474 reset, so the hub keeps what
`light set` last asked (host/served/realcmd.py) and the power-up companion re-sends it when the board reads another level (restore_lamp,
host/session/powerverb.py, called by host/served/realpowerup.py each look). Asked 0 stays 0. The record's rules are the motor supply's
(host/safety/supplywant.py recorded_value, shared here): no record in an existing state directory wants 1.0 -- the level the camera needs
for vision, measured on the bench (#1781) -- and a record that cannot be read restores nothing, because it may have been a deliberate 0."""

from __future__ import annotations

import logging
from pathlib import Path

from hwc.ops import jsonlog
from host.safety.supplywant import recorded_value, save_value
from hwc.motor.linkvocab import LIGHT_LEVEL_MAX

_LOG = logging.getLogger("host.safety.lampwant")
DEFAULT = 1.0  # the level the camera needs for vision (#1781: 0.5 still gave no corners where 1.0 gave 40)


def _level(value: object) -> float | None:
    """`value` as a lamp level (0-1), or None: a record written by this code holds one, anything else is unreadable."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
        return None
    return float(value)


class LampWant:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.want = _level(recorded_value(self.path, "level", DEFAULT))
        if self.want is None:
            jsonlog.event(
                _LOG,
                logging.ERROR,
                "lamp_want_unread",
                f"{self.path} cannot be read: the lamp is not set by itself",
            )
        self.why: str | None = (
            None  # why the last restore said no (None: nothing is owed, or the board reads what was asked)
        )

    def ask(self, level: float, keep: bool = True) -> None:
        """What `light set` asked (the level the board answered): kept across the hub's restarts. keep False: a level a slider passes on its
        way (tens a second): the restore follows it, the file waits for where it stops."""
        self.want = level
        if keep:
            save_value(self.path, "level", level)

    def unsaved(self, level: float, why: OSError) -> str:
        """The words of an `ask` whose record was not written: what the hub's next start does instead."""
        then = _level(recorded_value(self.path, "level", DEFAULT))
        instead = "does not send the lamp by itself" if then is None else f"sends light {then:g} again"
        return f"light {level:g} was not saved ({why}): the hub's next start {instead}"

    def due(self, board_level: float) -> bool:
        """One look: True when the board's level (LIGHTST) is not the level asked last, per mille for per mille."""
        return self.want is not None and round(self.want * LIGHT_LEVEL_MAX) != round(
            board_level * LIGHT_LEVEL_MAX
        )
