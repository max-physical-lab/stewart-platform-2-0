"""A ball test's program played by the tick of the running Balance (host/session/modes.py `play`): the orders go to the law at their time on the
host's clock, not after a client's round trips, and are the same on the simulator, the emulator and the real machine (control/balltests.py)."""

from __future__ import annotations

import math
from collections.abc import Callable

from control.balltests import CENTRE, PUSH_WAIT_S, REACH_MM, REST_MM, REST_S, REST_V, Program
from host.base.policyhooks import Targets, Throws


def check(program: Program, policy: object) -> None:
    """ValueError where a Balance of `policy` cannot run the program: it takes no target or no push, or the program's path leaves the reach or needs more
    tilt than the law's cone (with the numbers). Called before anything moves."""
    if not isinstance(policy, Targets) or (program.pushes and not isinstance(policy, Throws)):
        raise ValueError(
            f"test {program.test}: this Balance takes no {'push' if isinstance(policy, Targets) else 'target'}"
        )
    if program.path is not None:
        try:
            policy.check_path(program.path, REACH_MM)
        except ValueError as e:
            raise ValueError(f"test {program.test}: {e}") from None


class Play:
    """`law`: the Balance's policy, which `check` let the program pass; `start(t)`: called once, at the tick the ball has rested at CENTRE for REST_S and
    the program's clock begins, with its path if it has one; `told(x, y)`: each target, as it goes to the law; `pushed(t, v)`: each push, as made: the
    law let go of the ball at t."""

    def __init__(
        self,
        program: Program,
        law: Targets,
        start: Callable[[float], None],
        told: Callable[[float, float], None],
        pushed: Callable[[float, tuple[float, float]], None],
    ):
        self.program, self.law, self.start, self.told, self.pushed = program, law, start, told, pushed
        self.t0: float | None = None  # host s the clock began
        self.since: float | None = None  # host s the ball has been at CENTRE from (None: it is not there)
        self.at = CENTRE  # the target told last
        self.n = self.m = 0  # targets and pushes done with
        self.throwing: tuple[float, float] | None = None  # the push the law was told, until it is made

    def tick(self, t: float, est: dict) -> None:
        """The orders due at host time t, the ball as `est` has it (control/estimator.py state)."""
        if self.t0 is None and not self._started(t, est):
            return
        assert self.t0 is not None
        self._made()
        while self.n < len(self.program.targets) and self.program.targets[self.n][0] <= t - self.t0:
            self.at = self.program.targets[self.n][1:]
            self.law.set_target(self.at)
            self.told(*self.at)
            self.n += 1
        if self.m < len(self.program.pushes) and self.program.pushes[self.m][0] <= t - self.t0:
            self._push(t, est)
        kicks = () if self.program.path is None else self.program.path.kicks
        if self.m < len(kicks) and kicks[self.m].at <= t - self.t0:  # (the path makes it: here it is told)
            self.pushed(t, (kicks[self.m].vx, kicks[self.m].vy))
            self.m += 1

    def _started(self, t: float, est: dict) -> bool:
        if not est["ok"] or math.dist(est["pos"], CENTRE) > REST_MM:
            self.since = None
            return False
        if self.since is None:
            self.since = t
        if t - self.since < REST_S:
            return False
        self.t0 = t
        if self.program.path is not None:
            self.law.set_path(self.program.path, t)
        self.start(t)
        return True

    def _made(self) -> None:
        """The push the law was told, once it has let go of the ball; one it called off is never made."""
        if self.throwing is not None and isinstance(self.law, Throws) and self.law.thrown_at is not None:
            self.pushed(self.law.thrown_at, self.throwing)
            self.throwing = None

    def _push(self, t: float, est: dict) -> None:
        """The push that is due, once the ball rests where it was sent to for it; one that does not within PUSH_WAIT_S is not pushed."""
        assert self.t0 is not None and isinstance(self.law, Throws)
        when, vx, vy = self.program.pushes[self.m]
        if est["ok"] and math.dist(est["pos"], self.at) <= REST_MM and math.hypot(*est["vel"]) <= REST_V:
            self.law.throw(CENTRE, (vx, vy))
            self.told(*CENTRE)
            self.throwing = (vx, vy)
            self.m += 1
        elif t - self.t0 > when + PUSH_WAIT_S:
            self.m += 1
