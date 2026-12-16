"""The emulator's camera and ball (host/emu/emulator.py --camera-fd N): the sim's own camera model on the emulated machine's plant,
its frames written to a pipe the host reads as a camera (host/emu/emucam.py), and the world's hand (`ball` lines on stdin).

The camera is plant/sensor.py's Sensor (its seed and phase drawn as the live session draws them), on the plant inside the
emulator's MujocoPlant adapter (rig.world.p.plant, a plant.plant.Plant: the adapter has no model, visual or rig of its own;
`--plant crude` has no plant to look at, so the camera needs the mujoco one). The serving loop advances the world to the next
exposure at most (`next_event`), so a frame is exposed at its own time, not up to a chunk (4 ms, 12 mm of a 3 m/s flight)
after it; `pump` then writes each frame that is in (its ready time passed) as one row:

    ROW  "<5d": t, ready (plant s), u, v (px; NaN: not seen), d (px; NaN: none)
    TRUTH "<7d" (--camera-truth, tests only): the row and the ball's true x, y on the plate (mm)

The ball: `ball <act> [json]`, act one of host/contract/verbtable.py BALL_ACTIONS (host/world/world.py ball, the page's own actions). A push ends
on a schedule: this wire is world.ball's runner (`at`), its due actions run on the plant when the world reaches them (the serving
loop advances no further than `next_event`). The plant is the inner Plant, unpowered as the emulator's is: world.ball's paths
(pitch.release, _let_go: flush, release_ball, placed, park_ball, kick, push) read only Plant state.
"""

from __future__ import annotations

import heapq
import itertools
import json
import math
import os
import struct

import numpy as np

ROW = struct.Struct("<5d")
TRUTH = struct.Struct("<7d")
NAN = math.nan


class CamWire:
    FLAG = "--camera-fd"

    def __init__(self, plant, fd: int | None, seed: int, truth: bool = False):
        """plant: the inner plant.plant.Plant (rig.world.p.plant); fd: the pipe's write end (None: the frames go nowhere); seed: the
        emulator's."""
        if not hasattr(plant, "m"):
            raise ValueError(f"{self.FLAG} needs --plant mujoco: the crude plant has no world to look at")
        self.plant, self.fd, self.truth = plant, fd, truth
        self.rng = np.random.default_rng([seed, 7])  # (the camera's and the ball's draws: their own stream)
        self.sensor = self._sensor(plant, seed)
        self.rows = 0
        self.due: list = []  # (plant s, n, fn(plant)): the hand's scheduled actions (a push's end), a heap
        self._n = itertools.count()

    def _sensor(self, plant, seed: int):
        from plant.sensor import (
            Sensor,
        )  # the simulator loads only with a camera  # lazy: defers coal/mujoco/numba/scipy

        return Sensor.drawn(plant, self.rng)

    def _row(self, f) -> bytes:
        u, v = (NAN, NAN) if f.px is None else (float(f.px[0]), float(f.px[1]))
        d = NAN if f.d_px is None else float(f.d_px)
        if self.truth:
            x, y = (float(c) for c in np.asarray(f.truth, float)[:2])
            return TRUTH.pack(f.t, f.ready, u, v, d, x, y)
        return ROW.pack(f.t, f.ready, u, v, d)

    def at(self, t: float, fn) -> None:
        """world.ball's runner: fn(plant) once the world reaches plant s `t`."""
        heapq.heappush(self.due, (t, next(self._n), fn))

    def next_event(self) -> float:
        """Plant s of the next thing the camera or the hand does (an exposure, a frame coming in, a scheduled action): the world
        advances no further."""
        t, ready = self.sensor.idle_until()
        return min(t + 1e-12, ready + 1e-12, self.due[0][0] if self.due else math.inf)

    def pump(self) -> int:
        """The hand's due actions, a ball that reached the table taken out of the world (host/world/world.py fell), then expose if due
        and write every frame that is in; the number written."""
        from host.world import world  # lazy: defers coal/numba/scipy

        while self.due and self.due[0][0] <= self.plant.t:
            heapq.heappop(self.due)[2](self.plant)
        world.fell(self.plant)
        out = [self._row(f) for f in self.sensor.update()]
        if out and self.fd is not None:
            try:
                os.write(
                    self.fd, b"".join(out)
                )  # (a blocking pipe: a host that stopped reading stalls the emulator, as a full USB would)
            except (
                BrokenPipeError
            ):  # the host closed its end (its camera faulted, or it let the camera go): a camera unplugged, not the
                self.fd = None  # G474 gone; its frames go nowhere from now on, the machine runs on (it raised out of the serving loop and the
                return 0  # link went silent: a camera fault on the host became a dead machine, 8.4 s with no STATUS)
            self.rows += len(out)
        return len(out)

    def ball(self, act: str, msg: dict) -> dict | None:
        """The world's hand: host/world/world.py ball on the inner plant, this wire its runner (a push's end); `preview`: a throw's
        release and predicted flight, nothing thrown (world.preview)."""
        from host.world import world  # lazy: defers coal/numba/scipy

        return world.preview(self.plant, msg) if act == "preview" else world.ball(self.plant, self, self.rng, act, msg)


def parse_ball(line: str) -> tuple[str, dict]:
    """`ball <act> [json]` -> (act, msg)."""
    parts = line.split(maxsplit=2)
    return parts[1], json.loads(parts[2]) if len(parts) > 2 else {}
