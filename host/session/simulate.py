"""A script on the simulated machine, in this process: the host streaming it to the drives over the simulated USB (host/emu/cmachine.py wired: the
G474's C firmware) and the MuJoCo plant. What a routine's predicted tracking error is read from (host/routines/predict.py, POST /api/simulate).

Each run is a new machine, booted and on at pose 0, its draws (magnets, clocks, USB jitter) seeded by the script's name: a script's run does not
depend on which ran before it. A hub's runs are made in a child process (`Simulator`, host/base/worker.py: MuJoCo and the motion space hold the
GIL, a hub's 800 Hz tick must not wait on them), so any hub can ask for one, the real machine's too."""

from __future__ import annotations

import threading
import zlib
from typing import TYPE_CHECKING, Iterator

import numpy as np
from aiohttp import web

if TYPE_CHECKING:
    from hwc.serve.routines.script import Script

FPS = 60
TAIL = 0.2  # s past the script's end: the platform settling
SLACK_S = 2.0  # s past the planned way home and script: tick rounding (past it the run is refused as stuck)
SIMULATOR: web.AppKey["Simulator"] = web.AppKey("simulator")


class OnMachine:
    """`script` on a new simulated machine, from home: `steps()` yields the s into the script on the host's clock (negative on the way home), FPS
    a second until TAIL past its end; `sim` (host/session/siminproc.py Sim) is read between steps. `T`: its duration, `k` times the script's own
    (the speed cap). The machine's draws are seeded by `name`; `spaces`: the motion spaces (host/safety/guard.py Safety) kept between calls, by
    signature."""

    def __init__(self, name: str, script: Script, spaces: dict | None = None):
        from hwc.motor.rate import HOST_HZ

        from host.safety import admission
        from host.safety.guard import Safety
        from host.session.homeplan import home_plan
        from host.session.scriptrun import ScriptRun
        from host.session.siminproc import assemble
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
        home = home_plan(safety, p.rig, HOST_HZ, host.setpoint, p.home)  # (the fixed way: no speed)
        self._way_T = home.T
        played, self.k = admission.in_process(
            safety.mover, script, p.home, HOST_HZ
        )  # judged as served (host/safety/admission.py)
        mode = self.mode = host.mode = ScriptRun(name, home, runner.next, script=played)
        if mode.script.push:
            world.script_push(runner, mode, lambda: host.mode is mode)
        self.start, self.T = mode.t0 + home.T, mode.script.duration

    def steps(self) -> Iterator[float]:
        p, host, runner = self.sim.plant, self.sim.host, self.sim.runner
        t0 = p.t
        limit = self._way_T + self.T + TAIL + SLACK_S  # derived from the planned way home, not a guess
        for k in range(1, int(FPS * limit) + 1):  # at absolute times: no step's rounding adds up
            runner.advance(t0 + k / FPS)
            if host.lost or host.mode is not self.mode:
                raise RuntimeError(f"the machine left the script: {host.lost or type(host.mode).__name__}")
            elapsed = host.t - self.start
            yield elapsed
            if elapsed >= self.T + TAIL - 1e-9:
                return
        raise RuntimeError(f"{self.name} did not finish in {limit:.1f} s of simulated time")


class Simulator:
    def __init__(self, runs: str, qos: int | None = None, idle: float | None = None):
        """`runs`: the worker child's class (host/routines/predict.py). `qos`: the child's class for its calls (None: host/base/worker.py DEFAULT);
        `idle`: s without a call after which the child ends (None: it stays)."""
        self._runs_class = runs
        self.qos = qos
        self.idle = idle
        self._worker = None
        self._lock = threading.Lock()

    @property
    def has_child(self) -> bool:
        """A worker was made for the runs (none before the first is asked for)."""
        return self._worker is not None

    def ask(self, what: str, *args):
        """The child's method `what`, one at a time."""
        with self._lock:
            return self._child().call(what, *args).result()

    def _child(self):
        from host.base.worker import DEFAULT, Worker

        if self._worker is None:
            self._worker = Worker(self._runs_class, qos=DEFAULT if self.qos is None else self.qos, idle=self.idle)
        return self._worker

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()


async def _close(app: web.Application) -> None:
    app[SIMULATOR].close()


def add_routes(app: web.Application, simulator: Simulator) -> None:
    app[SIMULATOR] = simulator
    app.on_cleanup.append(_close)
