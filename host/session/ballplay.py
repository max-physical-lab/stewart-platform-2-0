"""A ball test's program played by the tick of the running Balance (host/session/modes.py `play`): the orders go to the law at their time on the
host's clock, not after a client's round trips, and are the same on the simulator, the emulator and the real machine (control/balltests.py)."""

from __future__ import annotations

import math
from collections.abc import Callable

from control.balltests import CENTRE, REST_MM, REST_S, Program
from host.base.policyhooks import Targets


class Play:
    """`law`: the Balance's policy; `start(t)`: called once, at the tick the ball has rested at CENTRE for REST_S and the program's clock begins;
    `told(x, y)`: each order, as it goes to the law."""

    def __init__(
        self, program: Program, law: Targets, start: Callable[[float], None], told: Callable[[float, float], None]
    ):
        self.program, self.law, self.start, self.told = program, law, start, told
        self.t0: float | None = None  # host s the clock began
        self.since: float | None = None  # host s the ball has been at CENTRE from (None: it is not there)
        self.n = 0  # orders given

    def tick(self, t: float, est: dict) -> None:
        """The orders due at host time t, the ball as `est` has it (control/estimator.py state)."""
        if self.t0 is None:
            if not est["ok"] or math.dist(est["pos"], CENTRE) > REST_MM:
                self.since = None
                return
            if self.since is None:
                self.since = t
            if t - self.since < REST_S:
                return
            self.t0 = t
            self.start(t)
        while self.n < len(self.program.targets) and self.program.targets[self.n][0] <= t - self.t0:
            _, x, y = self.program.targets[self.n]
            self.law.set_target((x, y))
            self.told(x, y)
            self.n += 1
