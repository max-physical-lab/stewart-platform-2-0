"""The platform's script run: a saved routine's path (the way home first, then the script about the home's end), followed on the one
script clock (Progress below). The sim's scenarios use the same class (ScriptRun(name, home_plan, t0, script=))."""

from __future__ import annotations

from collections import deque

import numpy as np

from host.rules.scriptmath import Script
from host.session.scenarios import SCENARIOS

POSE_TTL_S = 0.05  # s a target is good for: with no newer one by then the daemon brakes (host/served/orders.py sends targets with it, #1998)


class Progress:
    """The one script clock: the progress along a script (s, 0..duration), advanced by the tick's time."""

    def __init__(self, duration: float):
        self.duration = duration
        self.prog = 0.0
        self.last = None
        self.stood = 0.0  # s the clock stood still in all: the run is this far behind the time since its start

    def advance(self, now: float) -> float:
        # At most one target's life per pose sent: past it the daemon has braked the plate, and the run goes on from where it stopped instead of
        # cutting straight to a later point of the path (#1998).
        self._before = self.prog, self.last, self.stood
        gap = 0.0 if self.last is None else max(0.0, now - self.last)
        dt = min(gap, POSE_TTL_S)
        self.stood += gap - dt
        self.last = now
        self.prog = min(self.duration, self.prog + dt)
        return self.prog

    def withdraw(self) -> None:
        self.prog, self.last, self.stood = self._before


FOLLOW_S = 0.1  # s the machine's command may trail what the run asks for: the pose filter's own lag. Good REAL runs stay within 0.24 mm of the last 0.1 s of asks, and frozen ones (#1809) reach 8.7 mm


class Followed:
    """Whether the machine's command followed what the run asked for. The daemon filters and bounds every streamed pose, so the command can stop
    or lag with nothing tripped; a run that only counted its own clock then said `done` for a motion that was not made (#1811).
    The command must lie within the certified ball (space/error.py ERR: |mm| + rho * angle) of a pose asked for within the last FOLLOW_S."""

    def __init__(self) -> None:
        from space.error import ERR  # lazy: defers numba

        self.e, self.rho = float(ERR["e"]), float(ERR["rho"])
        self._asked: deque[tuple[float, np.ndarray]] = deque()  # (host s, pose)
        self.worst = 0.0  # mm of the ball's measure, the farthest it was from every recent ask
        self.since: float | None = None  # s into the script when it first left the ball (negative: on the way home)

    def look(self, t: float, asked: np.ndarray, command: np.ndarray, at: float) -> None:
        """One tick: `asked` is the pose the run asks for now, `command` where the machine's setpoint is, `at` the s into the script."""
        self._asked.append((t, asked))
        while len(self._asked) > 1 and self._asked[1][0] < t - FOLLOW_S:  # (an ask stands until the next one)
            self._asked.popleft()
        d = np.array([p for _, p in self._asked]) - command
        mm = np.linalg.norm(d[:, :3], axis=1) + self.rho * np.radians(np.linalg.norm(d[:, 3:], axis=1))
        off = float(mm.min()) if np.isfinite(mm).all() else np.inf  # (a command that cannot be read followed nothing)
        self.worst = max(self.worst, off)
        if off > self.e and self.since is None:
            self.since = at

    def withdraw(self) -> None:
        self._asked.pop()


class AtHome:
    """The way home of a plate that is home already: no time (T 0), ending where it stands."""

    T = 0.0

    def __init__(self, home):
        self.end = np.asarray(home, float)

    def __call__(self, t: float) -> np.ndarray:
        return self.end


class ScriptRun:
    frame = None  # (takes no camera frames)
    label = "script"  # the session mode it is (host/contract/modereg.py)

    def __init__(self, name: str, home_plan, t0: float, *, script: Script | None = None):
        """A script about its home: `script` is given by the real path (a routine's), else the sim's scenarios look `name` up."""
        self.name = name
        self.script = SCENARIOS[name] if script is None else script
        self.home = home_plan
        self.progress = Progress(home_plan.T + self.script.duration)  # one clock for the way home and the script
        self.followed = Followed()
        self.rebase(t0)

    def rebase(self, t0: float) -> None:
        """The run starts at `t0` (the real machine installs it under its lock, after it was built: host/served/reallive.py drive)."""
        self.t0 = self.progress.last = t0
        self._withdrawn_since: float | None = None
        self.too_slow: str | None = None

    def elapsed(self, t: float) -> float:
        """s into the script itself (negative on the way home)."""
        return self.progress.prog - self.home.T

    def pose(self, t: float, host) -> np.ndarray:
        self.progress.advance(t)
        if (at := self.elapsed(t)) < 0:  # going home: the planned move's own time
            asked = np.asarray(self.home(self.progress.prog), float)
        else:
            asked = self.home.end + self.script.trajectory(at)
        self.followed.look(t, asked, host.setpoint, at)
        return asked

    def delivery(self, sent: bool, now: float) -> None:
        """A withdrawn pose cannot move the clock or replace the last pose the plate could have followed."""
        if sent:
            self._withdrawn_since = None
            return
        self.progress.withdraw()
        self.followed.withdraw()
        if self._withdrawn_since is None:
            self._withdrawn_since = now
        elif now - self._withdrawn_since >= 1.0:
            self.too_slow = "the host was too slow to send the script's targets: none got through for 1 s"

    def over(self, t: float) -> bool:
        return self.progress.prog >= self.progress.duration

    def outcome(self) -> str:
        """How a run that reached its end is recorded: `done`; that the machine left the path it was given, by how much and when; or that the run stood
        still, so its recording's windows, cut from its start (`script_t0`), are late by that much at its end."""
        if self.too_slow:
            return self.too_slow
        f = self.followed
        if f.since is None:
            stood = self.progress.stood
            return "done" if stood <= POSE_TTL_S else f"stood still for {stood:.2f} s in all"
        when = f"{f.since:.1f} s in" if f.since >= 0 else "on the way home"
        return f"off its path by {f.worst:.1f} mm, first {when}"

    def state(self, t: float) -> dict:
        """The frame's `script`: name, s into the script (negative while the plate goes home first), its length, and the script's own label
        ("Routine wave" says which saved routine `routine` is)."""
        return {
            "name": self.name,
            "elapsed": round(self.elapsed(t), 3),
            "T": self.script.duration,
            "label": self.script.label,
        }
