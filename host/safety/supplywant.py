"""The motor supply's wanted state (#912). The G474's switch (PE4, host/machine/mpwr.py) is OFF after every G474 reset, so the hub keeps what it was
last asked (`power motor on|off`, host/session/powerverb.py) and sends ON again when it finds the supply off while `on` is wanted (restore_supply there,
called by the power-up companion). A deliberate off stays off. No record: `on` is wanted, on every machine (the supply is on normally and off only by
command; an emulated machine is new at each hub start, so it has none then: host/served/realsession.py own_file). A record that cannot be read may have
been a deliberate off: nothing is restored. A missing directory (a volume not mounted, a broken link) is such a record, not the lack of one."""

from __future__ import annotations

import json
import logging
from collections import deque
from pathlib import Path

from core.durable import replace_file
from host import jsonlog
from host.machine import mpwr

RESTORES_MAX = 3  # restores within WINDOW_S, then none: a board that resets on every power-up is not fed for ever
WINDOW_S = 60.0
_LOG = logging.getLogger("host.safety.supplywant")


def recorded(path: Path) -> str | None:
    """What a hub that starts now would want of the supply: the record's word, `on` with none, None when it cannot be read."""
    try:
        return json.loads(path.read_text())["want"]
    except FileNotFoundError:
        return "on" if path.parent.is_dir() else None
    except (OSError, ValueError, KeyError, TypeError):  # (unreadable, or not written by this code)
        return None


class SupplyWant:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.want = recorded(self.path)
        if self.want is None:
            jsonlog.event(
                _LOG,
                logging.ERROR,
                "motor_want_unread",
                f"{self.path} cannot be read: the motor supply is not switched on by itself",
            )
        self._off_since: float | None = None
        self._restores: deque[float] = deque(maxlen=RESTORES_MAX)
        self._gave_up = False

    def ask(self, state: str) -> None:
        """What `power motor <state>` asked: kept across the hub's restarts, and the restore count starts over."""
        self.want, self._off_since, self._gave_up = state, None, False
        self._restores.clear()
        replace_file(self.path, json.dumps({"want": state}).encode())

    def unsaved(self, state: str, why: OSError) -> str:
        """The words of an `ask` whose record was not written: what the hub's next start does instead."""
        then = (
            "switches the motor supply on again"
            if recorded(self.path) == "on"
            else "does not switch the motor supply on by itself"
        )
        return f"motor {state} was not saved ({why}): the hub's next start {then}"

    def due(self, supply: str | None, now: float) -> bool:
        """One look (`supply`: the switch as the board last said it; `now`: link s): True when an ON is owed now. It is owed once `on` is wanted and
        the supply has read off for the G474's off-dwell (an earlier ON is refused), at most RESTORES_MAX times in WINDOW_S."""
        if self.want != "on" or supply != "off":
            self._off_since = None
            return False
        if self._off_since is None:
            self._off_since = now
        if now - self._off_since < mpwr.DWELL_S:
            return False
        if len(self._restores) == RESTORES_MAX and now - self._restores[0] < WINDOW_S:
            if not self._gave_up:
                jsonlog.event(
                    _LOG,
                    logging.ERROR,
                    "motor_restore_gave_up",
                    f"the motor supply went off {RESTORES_MAX} times within {WINDOW_S:.0f} s of being restored: left off; `power motor on` tries again",
                )
                self._gave_up = True
            return False
        self._restores.append(now)
        self._off_since = None  # (the board says on a little later: the dwell is counted again before another ON)
        return True
