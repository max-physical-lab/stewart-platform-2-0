"""The agent page's simulated runs (was web/sim/view.js, which ran web/sim's
model in the page): a script (host/scripts.py) on the simulated machine —
the host streaming it to the drives over the simulated USB, the MuJoCo plant
— sampled for playback, as the control page's Script mode runs it live.

  GET  /api/simulate               {scripts: {name: label}}
  POST /api/simulate {scenario}    {name, label, T, fps, ratio, frames, ms}

frames: from the script's start (after the host's move home) to its end,
FPS a second: {t s, pose (the plate's true pose), joints (the machine's
joint vector there, 6×6 rad: what the page draws, no IK), setpoint (the host's),
q, qTarget, qd (rad, rad/s at the cranks: the encoders, the host's
command), load (each drive's share of its torque ceiling)}. One headless
session (host/live.py, never started: driven here) serves every run, a new
machine each, booted and on at pose 0, its draws (clocks, USB jitter) seeded
by the script's name: a script's run does not depend on which ran before it.
A run is kept (replaying is free) until the build products change
(space/scene.py stamp), when the session is built anew from them.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
import zlib

import numpy as np
from aiohttp import web

from .inspect import Refused, handler
from .live import Live
from .scripts import SCRIPTS

FPS = 60
TAIL = 0.2  # s past the script's end: the platform settling
HOME = 20  # s: the host's move home before a script, at most (past it the run is refused as stuck)
SIMULATOR = web.AppKey("simulator", object)


def _round(x, n: int = 5):
    return None if x is None else [round(float(v), n) for v in x]


class Simulator:
    def __init__(self):
        self._live: Live | None = None
        self._runs: dict[str, dict] = {}
        self._built = None  # the build products' stamp the session and the runs are of
        self._lock = threading.Lock()

    def scripts(self) -> dict:
        return {"scripts": {n: s.label for n, s in SCRIPTS.items()}}

    def run(self, name: str) -> dict:
        if not isinstance(name, str) or name not in SCRIPTS:
            raise Refused(f"scenario {name!r}: one of {list(SCRIPTS)}")
        from space.scene import ASSETS, stamp  # noqa: PLC0415
        now = stamp()
        if now == self._built and (kept := self._runs.get(name)):
            return kept  # not behind another script's run
        with self._lock:
            now = stamp()  # anew: a run ahead of this one may have taken seconds
            if now != self._built:  # rebuilt: the old session and runs are of other assets
                self._live, self._runs, self._built = None, {}, now
            if name not in self._runs:
                self._runs[name] = self._run(name, ASSETS)
            return self._runs[name]

    def _run(self, name: str, assets) -> dict:
        t0 = time.perf_counter()
        if self._live is None:
            rig = json.loads((assets / "rig.json").read_text())
            self._live = Live(rig, lambda _msg: None, powered=True, seed=0)  # booted, on at pose 0
        live = self._live
        live.rng = np.random.default_rng(zlib.crc32(name.encode()))
        live._build(live.ball, True)  # a new machine, its draws the script's (a new Live's own build is redrawn)
        live._apply({"type": "mode", "mode": "script"})
        live._apply({"type": "script", "name": name})
        frames, T, t0p = [], SCRIPTS[name].duration, live.plant.t
        for k in itertools.count(1):  # at absolute times: no step's rounding adds up
            live.runner.advance(t0p + k / FPS)
            live._power()  # as the session loop does after each chunk
            f = live._frame()
            h, s = f["host"], f["host"]["script"]
            if h["lost"] or h["mode"] != "script":
                raise RuntimeError(f"the machine left the script: {h['lost'] or h['mode']}")
            if s["elapsed"] >= 0:
                frames.append({"t": round(s["elapsed"], 5), "pose": _round(f["sim"]["world"]),
                               "joints": f["sim"]["joints"],
                               "setpoint": _round(h["setpoint"]), "q": _round(h["q"], 6),
                               "qTarget": _round(h["qTarget"], 6), "qd": _round(h["qd"], 5),
                               "load": _round(f["sim"]["load"], 4)})
            if s["elapsed"] >= T + TAIL:
                break
            if k > FPS * (HOME + T + TAIL):
                raise RuntimeError(f"{name} did not finish in {HOME + T + TAIL:.1f} s of simulated time")
        return {"name": name, "label": SCRIPTS[name].label, "T": T, "fps": FPS,
                "ratio": live.motion.planner.drive["ratio"], "frames": frames,
                "ms": round(1e3 * (time.perf_counter() - t0))}


def add_routes(app: web.Application, local) -> None:
    app[SIMULATOR] = Simulator()
    app.router.add_get("/api/simulate", handler("simulate", local, lambda a, _body: a[SIMULATOR].scripts()))
    app.router.add_post("/api/simulate", handler("simulate", local,
                                                 lambda a, body: a[SIMULATOR].run(body.get("scenario"))))
