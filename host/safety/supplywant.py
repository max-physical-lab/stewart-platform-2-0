"""The motor supply's wanted state (#912). The G474's switch (PE4, host/machine/motorsupply.py) is OFF after every G474 reset, so the hub keeps what it was
last asked (`power motor on|off`, host/session/powerverb.py) and sends ON again when it finds the supply off while `on` is wanted (restore_supply there,
called by the power-up companion). A deliberate off stays off. No record: `on` is wanted, on every machine (the supply is on normally and off only by
command; an emulated machine is new at each hub start, so it has none then: host/served/realsession.py own_file). A record that cannot be read may have
been a deliberate off: nothing is restored. A missing directory (a volume not mounted, a broken link) is such a record, not the lack of one."""

from __future__ import annotations

import json
import logging
from collections import deque
from pathlib import Path
from typing import TypeVar

from hwc.ops.durable import replace_file
from hwc.ops import jsonlog
from host.machine import motorsupply

RESTORES_MAX = 3  # restores within WINDOW_S, then none: a board that resets on every power-up is not fed for ever
WINDOW_S = 60.0
SAY_EVERY_S = 60.0  # a reason that stays is said again this often (wall s); a changed reason is said at once
_LOG = logging.getLogger("host.safety.supplywant")
_T = TypeVar("_T")


def recorded_value(path: Path, key: str, default: _T) -> _T | None:
    """A last-asked record's value (`key` in the JSON at `path`): the stored value, `default` with no record in an
    existing directory, None when it cannot be read -- a missing directory included, which hides what was asked."""
    try:
        return json.loads(path.read_text())[key]
    except FileNotFoundError:
        return default if path.parent.is_dir() else None
    except (OSError, ValueError, KeyError, TypeError):  # (unreadable, or not written by this code)
        return None


def save_value(path: Path, key: str, value: object) -> None:
    """The record at `path` holding `value` under `key`, written whole (hwc.ops.durable.replace_file)."""
    replace_file(path, json.dumps({key: value}).encode())


def recorded(path: Path) -> str | None:
    """What a hub that starts now would want of the supply: the record's word, `on` with none, None when it cannot be read."""
    return recorded_value(path, "want", "on")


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
        self.why: str | None = None  # why the last due() said no (None: nothing is owed, or the supply is on)
        self._said: str | None = None
        self._said_at = float("-inf")

    def note(self, why: str | None, wall: float) -> None:
        """Log why an ON is not sent: once when the reason changes, then every SAY_EVERY_S while it stays (not on every look). None: nothing to say."""
        if why is None:
            self._said = None
            return
        if why == self._said and wall - self._said_at < SAY_EVERY_S:
            return
        self._said, self._said_at = why, wall
        jsonlog.event(
            _LOG,
            logging.WARNING,
            "motor_restore_waiting",
            f"the motor supply is wanted on and is not switched on yet: {why}",
        )

    def ask(self, state: str) -> None:
        """What `power motor <state>` asked: kept across the hub's restarts, and the restore count starts over."""
        self.want, self._off_since, self._gave_up = state, None, False
        self._restores.clear()
        save_value(self.path, "want", state)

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
            self.why = (
                None if self.want == "on" and supply == "on" else f"the supply reads {supply!r}, want {self.want!r}"
            )
            return False
        if self._off_since is None:
            self._off_since = now
        if now - self._off_since < motorsupply.DWELL_S:
            # no elapsed time in the words: note() says a reason again only when they change
            self.why = f"the supply has not yet read off for the {motorsupply.DWELL_S:.2f} s dwell (link s)"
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
            self.why = f"restored {RESTORES_MAX} times within {WINDOW_S:.0f} s: left off"
            return False
        self._restores.append(now)
        self._off_since = None  # (the board says on a little later: the dwell is counted again before another ON)
        self.why = None
        return True
