"""The agent page's simulated runs: a script (host/scripts.py) on the simulated machine — the host streaming it to the drives over the
simulated USB (host/emu/cmachine.py wired: the G474's C firmware), the MuJoCo plant — sampled for playback.

  GET  /api/simulate               {scripts: {name: label}}
  POST /api/simulate {scenario}    {name, label, T, fps, ratio, frames, ms}

frames: from the script's start (after the host's certified move home: host/served/realtwin.py home_plan) to its end, FPS a second:
{t s, pose (the plate's true pose), joints (the machine's joint vector there, 6×6 rad: what the page draws, no IK), setpoint (the
host's), q, qTarget, qd (rad, rad/s at the cranks: the encoders, the host's command), load (each drive's share of its torque
ceiling)}. Each run is a new machine, booted and on at pose 0, its draws (magnets, clocks, USB jitter) seeded by the script's name: a
script's run does not depend on which ran before it. The runs are made in a child process (host/worker.py: MuJoCo and the motion
space hold the GIL, a hub's 800 Hz tick must not wait on them), so any simulated hub serves them; a run is kept (replaying is free)
until the build products change (space/scene.py stamp).
"""

from __future__ import annotations

import threading
import time
import zlib

import numpy as np
from aiohttp import web

from .inspect import Refused, handler
from .scripts import SCRIPTS

FPS = 60
TAIL = 0.2  # s past the script's end: the platform settling
HOME_TIMEOUT_S = 20  # s: the host's move home before a script, at most (past it the run is refused as stuck)
SIMULATOR: web.AppKey["Simulator"] = web.AppKey("simulator")


def _round(x, n: int = 5):
    return None if x is None else [round(float(v), n) for v in x]


def run(name: str, spaces: dict | None = None) -> dict:
    """`name` on a new simulated machine; `spaces`: the motion spaces (host/safety/guard.py Safety) kept between runs, by signature."""
    from plant import joints

    from .dynamics import model_for
    from .emu.cmachine import wired
    from .host import Host
    from .hostframe import block, drawn
    from .machine import machine_clocks
    from .rate import RATE
    from .runner import Runner
    from .safety.guard import Safety
    from .scriptrun import ScriptRun
    from .served.realtwin import home_plan
    from .shadow.plantver import plant as make_plant
    from . import world

    t_wall = time.perf_counter()
    rng = np.random.default_rng(zlib.crc32(name.encode()))
    abs0 = rng.uniform(0, 2 * np.pi, 6)  # each drive's magnet at pose 0 (0x35)
    clocks, tim = machine_clocks(rng)
    p = make_plant("golf", None, clocks=clocks, abs0=abs0)  # booted, on at pose 0
    machine, link = wired(p, tim, rng)
    host = Host(p.rig, RATE)
    machine.calibrate_host(host)  # the magnets' zero error, as the hub's calibration file holds it
    runner = Runner(host, machine, link=link)
    spaces = {} if spaces is None else spaces
    if (safety := spaces.get(p.signature)) is None:  # npm run space since the last run: the old space is moot
        for old in spaces.values():
            old.wall.close()
        spaces.clear()
        safety = spaces[p.signature] = Safety(p.signature)
    home = home_plan(safety, p.rig, RATE, host.setpoint, p.home)
    mode = host.mode = ScriptRun(name, home, runner.next)
    if mode.script.push:
        world.script_push(runner, mode, lambda: host.mode is mode)
    adr, start, T = drawn(p).adr, mode.t0 + home.T, mode.script.duration
    frames, t0 = [], p.t
    for k in range(1, int(FPS * (HOME_TIMEOUT_S + T + TAIL)) + 1):  # at absolute times: no step's rounding adds up
        runner.advance(t0 + k / FPS)
        if host.lost or host.mode is not mode:
            raise RuntimeError(f"the machine left the script: {host.lost or type(host.mode).__name__}")
        # s into the script on the host's clock: negative on the way home, past T into the tail
        elapsed = host.t - start
        if elapsed >= 0:
            h = block(host, machine.status())
            frames.append({"t": round(elapsed, 5), "pose": _round(p.pose()),
                           "joints": joints.rounded(p.d.qpos[adr]),  # per leg, as the run files and the agent page have them
                           "setpoint": _round(h["setpoint"]), "q": _round(h["q"], 6),
                           "qTarget": _round(h["qTarget"], 6), "qd": _round(h["qd"], 5),
                           "load": _round(machine.take_load(), 4)})
        if elapsed >= T + TAIL - 1e-9:
            return {"name": name, "label": SCRIPTS[name].label, "T": T, "fps": FPS,
                    "ratio": model_for(p.rig).drive["ratio"], "frames": frames,
                    "ms": round(1e3 * (time.perf_counter() - t_wall))}
    raise RuntimeError(f"{name} did not finish in {HOME_TIMEOUT_S + T + TAIL:.1f} s of simulated time")


class Runs:
    """The worker child's state (host/worker.py): the motion space kept, a run per call."""

    def __init__(self):
        self.spaces: dict = {}

    def run(self, call, name: str) -> dict:
        return run(name, self.spaces)


class Simulator:
    def __init__(self, make=None):
        """`make(name)`: a run's dict (default: the worker child's)."""
        self._make = make or self._in_child
        self._worker = None
        self._runs: dict[str, dict] = {}
        self._built = None  # the build products' stamp the runs are of
        self._lock = threading.Lock()

    def scripts(self) -> dict:
        return {"scripts": {n: s.label for n, s in SCRIPTS.items()}}

    def run(self, name: str) -> dict:
        if not isinstance(name, str) or name not in SCRIPTS:
            raise Refused(f"scenario {name!r}: one of {list(SCRIPTS)}")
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

    def _in_child(self, name: str) -> dict:
        from .worker import DEFAULT, Worker
        if self._worker is None:
            self._worker = Worker("host.simulate:Runs", qos=DEFAULT)
        return self._worker.call("run", name).result()

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()


async def _close(app: web.Application) -> None:
    app[SIMULATOR].close()


def add_routes(app: web.Application) -> None:
    app[SIMULATOR] = Simulator()
    app.on_cleanup.append(_close)
    app.router.add_get("/api/simulate", handler("simulate", lambda a, _body: a[SIMULATOR].scripts()))
    app.router.add_post("/api/simulate", handler("simulate", lambda a, body: a[SIMULATOR].run(body.get("scenario"))))
