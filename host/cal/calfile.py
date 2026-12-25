"""The lines of a judgement: `Check`, one value against its limit, and `Outcome`, the checks and numbers of one analysis
(host/safety/ladder.py and trialmeter.py: a trial's; ident/wiring_motion.py: the probe's)."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Check:
    """One line of a gate: `value` against `limit` (`ok`), a hard gate or a warning (`warn`: reported, does not fail)."""

    name: str
    value: float | str | None
    limit: str
    ok: bool
    warn: bool = False
    note: str = ""


@dataclass
class Outcome:
    """What an analysis gives: its checks and its numbers."""

    checks: list[Check] = field(default_factory=list)
    values: dict = field(default_factory=dict)

    def check(self, name, value, limit: str, ok: bool, warn: bool = False, note: str = "") -> None:
        v = (
            float(value)
            if isinstance(value, (int, float, np.floating, np.integer)) and not isinstance(value, bool)
            else value
        )
        self.checks.append(Check(name, v, limit, bool(ok), warn, note))
