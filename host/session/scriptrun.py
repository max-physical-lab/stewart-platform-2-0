"""The platform's script run: a saved routine's path (the way home first, then the script about the home's end), followed on the one
script clock (Progress below), paused and resumed through it. The sim's scenarios use the same class (ScriptRun(name, home_plan, t0, script=)).

A pause or a resume takes EASE s to slow to rest / get back to speed, so the command is never a step.
"""

from __future__ import annotations


import numpy as np

from host.base.rigdata import EASE
from host.rules.scriptmath import Script
from host.session.scenarios import SCENARIOS


class Progress:
    """The one script clock: the progress along a script (s, 0..duration), advanced by the tick's time at a rate that eases toward 1
    while it runs and toward 0 while it is paused (`ease` s each way: the command is never a step). In both the hub and simulator, a pause or a resume is `want = False` / `True`."""

    def __init__(self, duration: float, ease: float = EASE):
        self.duration, self.ease = duration, ease
        self.prog = 0.0
        self.rate = 1.0
        self.want = True
        self.last = None

    def advance(self, now: float) -> float:
        dt = 0.0 if self.last is None else max(0.0, now - self.last)
        self.last = now
        goal = 1.0 if self.want else 0.0
        self.rate += max(-dt / self.ease, min(dt / self.ease, goal - self.rate))
        self.prog = min(self.duration, self.prog + self.rate * dt)
        return self.prog


class AtHome:
    """The way home of a plate that is home already: no time (T 0), ending where it stands. A routine is run as it is compiled: it starts from home, and
    bringing the plate there is a Move of its own (host/served/realscripts.py)."""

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
        self.t0 = t0
        self.progress = Progress(self.script.duration)
        self.progress.last = (
            t0 + home_plan.T
        )  # the script clock starts where the way home ends, not at the first tick that asks for it

    @classmethod
    def at(cls, name: str, home, t0: float, *, script: Script) -> "ScriptRun":
        """A routine's run from the plate's home: `script`'s trajectory about `home` from the first tick (nothing precedes it)."""
        return cls(name, AtHome(home), t0, script=script)

    def elapsed(self, t: float) -> float:
        """s into the script itself (0 while going home, a sim script's)."""
        return self.progress.prog

    def pose(self, t: float, host) -> np.ndarray:
        if t - self.t0 < self.home.T:  # going home: the planned move's own time
            return self.home(t - self.t0)
        return self.home.end + self.script.trajectory(self.progress.advance(t))

    def over(self, t: float) -> bool:
        return self.elapsed(t) >= self.script.duration

    def state(self, t: float) -> dict:
        """The frame's `script` (name, s into the script, its length, and the script's own label: "Routine wave" says which saved routine `routine` is)."""
        return {
            "name": self.name,
            "elapsed": round(self.elapsed(t), 3),
            "T": self.script.duration,
            "label": self.script.label,
        }
