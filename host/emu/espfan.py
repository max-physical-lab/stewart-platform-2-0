"""The emulated ESP32-C3's cooling fan: the words and the start-up kick of firmware/esp32c3-link/src/fanline.h in Python (tests/test_fan_parity.py
compiles that header and holds this to it, line by line). The fan changes nothing physical in the simulation: it only has a state the host reads
back through the same AUX line as on the bench (host/machine/fan.py)."""

from __future__ import annotations

import re

PM_MAX, KICK_PM, KICK_MS = 1000, 160, 1000
_SET = re.compile(r"fan [ \t\n\v\f\r]*([+-]?\d+)")  # (C's `%d`: leading white space, a sign; then the end of the line)


def _after(now: int, until: int) -> bool:
    """fanline.h `(int32_t)(now - until) >= 0` on the ms clock, which wraps at 2^32."""
    d = (now - until) & 0xFFFFFFFF
    return d - (1 << 32) >= 0 if d >= 1 << 31 else d >= 0


class EspFan:
    def __init__(self) -> None:
        self.pm, self.kick, self.until = 0, False, 0

    def duty(self, now: int) -> int:
        """The per-mille at the pin at `now` (ms): the kick's while it runs, else the target."""
        if self.kick and _after(now, self.until):
            self.kick = False
        return KICK_PM if self.kick else self.pm

    def line(self, c: str, now: int) -> str | None:
        """The answer to command `c` at `now` (ms since boot), None when `c` is no fan command."""
        if c != "fan" and not c.startswith("fan "):
            return None
        if c != "fan":
            m = _SET.fullmatch(c)
            if m is None or not 0 <= int(m[1]) <= PM_MAX:
                return f"? fan <pm 0-{PM_MAX}>"
            self._set(int(m[1]), now)
        return f"fan pm={self.pm} duty={self.duty(now)} kick={int(self.kick)}"

    def _set(self, pm: int, now: int) -> None:
        self.duty(now)  # (a finished kick is over before the new target)
        if self.pm == 0 and 0 < pm < KICK_PM:
            self.kick, self.until = True, (now + KICK_MS) & 0xFFFFFFFF
        if pm == 0:
            self.kick = False
        self.pm = pm
