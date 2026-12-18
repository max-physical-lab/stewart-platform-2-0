"""The agent page's simulated runs: a script (host/session/scenarios.py) on the simulated machine — the host streaming it to the drives over the
simulated USB (host/emu/cmachine.py wired: the G474's C firmware), the MuJoCo plant — sampled for playback.

  GET  /api/simulate               {scenarios: {name: label}}
  POST /api/simulate {scenario}    {name, label, T, k, fps, ratio, frames, ms}   (k: the slow-down the speed cap took; 1: as asked)

The real machine's hub serves it too, for `predict` alone (host/routines/predict.py): it plays no scenario (`plays`).

frames: from the script's start (after the host's certified move home: host/session/homeplan.py home_plan) to its end, FPS a second:
{t s, pose (the plate's true pose), joints (the machine's joint vector there, 6×6 rad: what the page draws, no IK), setpoint (the
host's), q, qTarget, qd (rad, rad/s at the cranks: the encoders, the host's command), load (each drive's share of its torque
ceiling)}. Each run is a new machine, booted and on at pose 0, its draws (magnets, clocks, USB jitter) seeded by the script's name: a
script's run does not depend on which ran before it. The runs are made in a child process (host/base/worker.py: MuJoCo and the motion
space hold the GIL, a hub's 800 Hz tick must not wait on them), so any hub can ask it; a run is kept (replaying is free)
until the build products change (space/scene.py stamp).
"""

from __future__ import annotations

import threading
import time
import zlib
from typing import TYPE_CHECKING, Iterator

import numpy as np
from aiohttp import web

from host.base.refused import Refused
from host.session.scenarios import SCENARIOS

if TYPE_CHECKING:
    from host.rules.scriptmath import Script

FPS = 60
TAIL = 0.2  # s past the script's end: the platform settling
HOME_TIMEOUT_S = 20  # s: the host's move home before a script, at most (past it the run is refused as stuck)
SIMULATOR: web.AppKey["Simulator"] = web.AppKey("simulator")


def _round(x, n: int = 5):
    return None if x is None else [round(float(v), n) for v in x]


class OnMachine:
    """`script` on a new simulated machine, from home: `steps()` yields the s into the script on the host's clock (negative on the way home), FPS
    a second until TAIL past its end; `sim` (host/session/siminproc.py Sim) is read between steps. `T`: its duration, `k` times the script's own
    (the speed cap). The machine's draws are seeded by `name`; `spaces`: the motion spaces (host/safety/guard.py Safety) kept between calls, by
    signature."""

    def __init__(self, name: str, script: Script, spaces: dict | None = None):
        from host.session.siminproc import assemble
        from host.base.rate import HOST_HZ
        from host.safety import admission
        from host.safety.guard import Safety
        from host.session.scriptrun import ScriptRun
        from host.session.homeplan import home_plan
        from host.world import world

        rng = np.random.default_rng(zlib.crc32(name.encode()))
        self.name, self.sim = name, assemble(rng)  # booted, on at pose 0
        p, host, runner = self.sim.plant, self.sim.host, self.sim.runner
        spaces = {} if spaces is None else spaces
        if (safety := spaces.get(p.signature)) is None:  # npm run space since the last run: the old space is moot
            for old in spaces.values():
                old.wall.close()
            spaces.clear()
            safety = spaces[p.signature] = Safety(p.signature)
        home = home_plan(safety, p.rig, HOST_HZ, host.setpoint, p.home)
        played, self.k = admission.in_process(
            safety.mover, script, p.home, HOST_HZ
        )  # judged as served (host/safety/admission.py)
        mode = self.mode = host.mode = ScriptRun(name, home, runner.next, script=played)
        if mode.script.push:
            world.script_push(runner, mode, lambda: host.mode is mode)
        self.start, self.T, self.home_s = mode.t0 + home.T, mode.script.duration, home.T

    def steps(self) -> Iterator[float]:
        p, host, runner = self.sim.plant, self.sim.host, self.sim.runner
        t0 = p.t
        for k in range(
            1, int(FPS * (HOME_TIMEOUT_S + self.T + TAIL)) + 1
        ):  # at absolute times: no step's rounding adds up
            runner.advance(t0 + k / FPS)
            if host.lost or host.mode is not self.mode:
                raise RuntimeError(f"the machine left the script: {host.lost or type(host.mode).__name__}")
            elapsed = host.t - self.start
            yield elapsed
            if elapsed >= self.T + TAIL - 1e-9:
                return
        raise RuntimeError(f"{self.name} did not finish in {HOME_TIMEOUT_S + self.T + TAIL:.1f} s of simulated time")


def run(name: str, spaces: dict | None = None) -> dict:
    """`name` on a new simulated machine (OnMachine), sampled for playback."""
    from plant import joints

    from host.rules.dynamics import model_for
    from host.session.hostframe import NO_SILENCE, block, drawn

    t_wall = time.perf_counter()
    on = OnMachine(name, SCENARIOS[name], spaces)
    p, machine, host = on.sim.plant, on.sim.machine, on.sim.host
    adr, frames = drawn(p).adr, []
    for elapsed in on.steps():
        if elapsed >= 0:  # (negative on the way home)
            h = block(host, machine.status(), machine.hold_enable, silence=NO_SILENCE)
            frames.append(
                {
                    "t": round(elapsed, 5),
                    "pose": _round(p.pose()),
                    "joints": joints.rounded(p.d.qpos[adr]),  # per leg, as the run files and the agent page have them
                    "setpoint": _round(h["setpoint"]),
                    "q": _round(h["q"], 6),
                    "qTarget": _round(h["qTarget"], 6),
                    "qd": _round(h["qd"], 5),
                    "load": _round(machine.take_load(), 4),
                }
            )
    # T: the run's duration (the script stretched by k, the speed cap); label: the script's own, unstretched
    return {
        "name": name,
        "label": SCENARIOS[name].label,
        "T": on.T,
        "k": on.k,
        "fps": FPS,
        "ratio": model_for(p.rig).drive["ratio"],
        "frames": frames,
        "ms": round(1e3 * (time.perf_counter() - t_wall)),
    }


class Runs:
    """The worker child's state (host/base/worker.py): the motion space kept, a run per call."""

    def __init__(self):
        self.spaces: dict = {}

    def run(self, call, name: str) -> dict:
        return run(name, self.spaces)


class Simulator:
    def __init__(
        self,
        make=None,
        runs: str = "host.session.simulate:Runs",
        qos: int | None = None,
        idle: float | None = None,
        plays: bool = True,
    ):
        """`make(name)`: a run's dict (default: the worker child's); `runs`: the child's class (a Runs with more to ask: host/routines/predict.py).
        `qos`: the child's class for its calls (None: host/base/worker.py DEFAULT); `idle`: s without a call after which the child ends (None: it
        stays); `plays` False: no scenario is run here."""
        self._make = make or self._in_child
        self._runs_class = runs
        self.qos = qos
        self.idle = idle
        self.plays = plays
        self._worker = None
        self._runs: dict[str, dict] = {}
        self._built = None  # the build products' stamp the runs are of
        self._lock = threading.Lock()

    @property
    def has_child(self) -> bool:
        """A worker was made for the runs (none before the first is asked for)."""
        return self._worker is not None

    def scenarios(self) -> dict:
        return {"scenarios": {n: s.label for n, s in SCENARIOS.items()} if self.plays else {}}

    def ask(self, what: str, *args):
        """The child's method `what`, one at a time with the runs."""
        with self._lock:
            return self._child().call(what, *args).result()

    def run(self, name: object) -> dict:
        if not self.plays:
            raise Refused("this hub plays no scenario (it is the real machine's): it answers `predict` only")
        if not isinstance(name, str) or name not in SCENARIOS:
            raise Refused(f"scenario {name!r}: one of {list(SCENARIOS)}")
        from space.scene import stamp

        if stamp() == self._built and (kept := self._runs.get(name)):
            return kept  # not behind another script's run
        with self._lock:
            now = stamp()  # anew: a run ahead of this one may have taken seconds
            if now != self._built:  # rebuilt: the old runs are of other assets
                self._runs, self._built = {}, now
            if name not in self._runs:
                self._runs[name] = self._make(name)
            return self._runs[name]

    def _child(self):
        from host.base.worker import DEFAULT, Worker

        if self._worker is None:
            self._worker = Worker(self._runs_class, qos=DEFAULT if self.qos is None else self.qos, idle=self.idle)
        return self._worker

    def _in_child(self, name: str) -> dict:
        return self._child().call("run", name).result()

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()


async def _close(app: web.Application) -> None:
    app[SIMULATOR].close()


def add_routes(app: web.Application, simulator: Simulator | None = None) -> None:
    app[SIMULATOR] = simulator or Simulator()
    app.on_cleanup.append(_close)
