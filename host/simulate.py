"""The agent page's simulated runs (was web/sim/view.js, which ran web/sim's
model in the page): a script (host/scripts.py) on the simulated machine —
the host streaming it to the drives over the simulated USB, the MuJoCo plant
— sampled for playback, as the control page's Script mode runs it live.

  GET  /api/simulate               {scripts: {name: label}}
  POST /api/simulate {scenario}    {name, label, T, fps, ratio, frames, ms}

frames: from the script's start (after the host's move home) to its end,
FPS a second: {t s, pose (the plate's true pose), setpoint (the host's),
q, qTarget, qd (rad, rad/s at the cranks: the encoders, the host's
command), load (each drive's share of its torque ceiling)}. One headless
session (host/live.py, never started: driven here) serves every run, a new
machine each, booted and on at pose 0; a run is kept (the same script, the
same run: replaying is free).
"""

from __future__ import annotations

import json
import threading
import time

from aiohttp import web

from .inspect import Refused, handler
from .live import Live
from .scripts import SCRIPTS

FPS = 60
TAIL = 0.2  # s past the script's end: the platform settling
SIMULATOR = web.AppKey("simulator", object)


def _round(x, n: int = 5):
    return None if x is None else [round(float(v), n) for v in x]


class Simulator:
    def __init__(self):
        self._live: Live | None = None
        self._runs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def scripts(self) -> dict:
        return {"scripts": {n: s.label for n, s in SCRIPTS.items()}}

    def run(self, name: str) -> dict:
        if not isinstance(name, str) or name not in SCRIPTS:
            raise Refused(f"scenario {name!r}: one of {list(SCRIPTS)}")
        with self._lock:
            if name not in self._runs:
                self._runs[name] = self._run(name)
            return self._runs[name]

    def _run(self, name: str) -> dict:
        t0 = time.perf_counter()
        if self._live is None:
            from space.scene import ASSETS  # noqa: PLC0415
            rig = json.loads((ASSETS / "rig.json").read_text())
            self._live = Live(rig, lambda _msg: None, powered=True, seed=0)  # booted, on at pose 0
        else:
            self._live._build(self._live.ball, True)  # a new machine
        live = self._live
        live._apply({"type": "mode", "mode": "script"})
        live._apply({"type": "script", "name": name})
        frames, T = [], SCRIPTS[name].duration
        while True:
            live.runner.advance(live.plant.t + 1 / FPS)
            live._power()  # as the session loop does after each chunk
            f = live._frame()
            h, s = f["host"], f["host"]["script"]
            if h["lost"] or h["mode"] != "script":
                raise RuntimeError(f"the machine left the script: {h['lost'] or h['mode']}")
            if s["elapsed"] >= 0:
                frames.append({"t": round(s["elapsed"], 5), "pose": _round(f["sim"]["world"]),
                               "setpoint": _round(h["setpoint"]), "q": _round(h["q"], 6),
                               "qTarget": _round(h["qTarget"], 6), "qd": _round(h["qd"], 5),
                               "load": _round(f["sim"]["load"], 4)})
            if s["elapsed"] >= T + TAIL:
                break
        return {"name": name, "label": SCRIPTS[name].label, "T": T, "fps": FPS,
                "ratio": live.motion.planner.drive["ratio"], "frames": frames,
                "ms": round(1e3 * (time.perf_counter() - t0))}


def add_routes(app: web.Application, local) -> None:
    app[SIMULATOR] = Simulator()
    app.router.add_get("/api/simulate", handler("simulate", local, lambda a, _body: a[SIMULATOR].scripts()))
    app.router.add_post("/api/simulate", handler("simulate", local,
                                                 lambda a, body: a[SIMULATOR].run(body.get("scenario"))))
