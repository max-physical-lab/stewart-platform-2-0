"""The emulator's camera and ball (host/emulator.py --camera-fd N): the sim's own camera model on the emulated machine's plant,
its frames written to a pipe the host reads as a camera (host/emucam.py), and the world's hand (`ball` lines on stdin).

The camera is balance/sensor.py's Sensor (its seed and phase drawn as the live session draws them), on the plant inside the
emulator's MujocoPlant adapter (rig.world.p.plant, a balance.plant.Plant: the adapter has no model, visual or rig of its own;
`--plant crude` has no plant to look at, so the camera needs the mujoco one). The serving loop advances the world to the next
exposure at most (`next_exposure`), so a frame is exposed at its own time, not up to a chunk (4 ms, 12 mm of a 3 m/s flight)
after it; `pump` then writes each frame that is in (its ready time passed) as one row:

    ROW  "<5d": t, ready (plant s), u, v (px; NaN: not seen), d (px; NaN: none)
    TRUTH "<7d" (--camera-truth, tests only): the row and the ball's true x, y on the plate (mm)

The ball: `ball place|drop|throw|remove [json]` (host/world.py ball, the page's own actions; flick and push are not offered:
push schedules on the session's runner, which the emulator has none of). The plant is the inner Plant, unpowered as the
emulator's is: world.ball's paths (pitch.release, _let_go: flush, release_ball, placed, park_ball) read only Plant state.
"""

from __future__ import annotations

import json
import math
import os
import struct

import numpy as np

ROW = struct.Struct("<5d")
TRUTH = struct.Struct("<7d")
BALL_ACTS = ("place", "drop", "throw", "remove")
NAN = math.nan


class CamWire:
    def __init__(self, plant, fd: int, seed: int, truth: bool = False):
        """plant: the inner balance.plant.Plant (rig.world.p.plant); fd: the pipe's write end; seed: the emulator's."""
        from balance.sensor import Sensor  # noqa: PLC0415 — the simulator loads only with a camera

        if not hasattr(plant, "m"):
            raise ValueError("--camera-fd needs --plant mujoco: the crude plant has no world to look at")
        self.plant, self.fd, self.truth = plant, fd, truth
        self.rng = np.random.default_rng([seed, 7])  # (the camera's and the ball's draws: their own stream)
        self.sensor = Sensor.drawn(plant, self.rng)
        self.rows = 0

    def next_exposure(self) -> float:
        """Plant s of the next thing the camera does (an exposure, or a frame coming in): the world advances no further."""
        t, ready = self.sensor.idle_until()
        return min(t + 1e-12, ready + 1e-12)

    def pump(self) -> int:
        """Expose if due and write every frame that is in; the number written."""
        out = []
        for f in self.sensor.update():
            u, v = (NAN, NAN) if f.px is None else (float(f.px[0]), float(f.px[1]))
            d = NAN if f.d_px is None else float(f.d_px)
            if self.truth:
                x, y = (float(c) for c in np.asarray(f.truth, float)[:2])
                out.append(TRUTH.pack(f.t, f.ready, u, v, d, x, y))
            else:
                out.append(ROW.pack(f.t, f.ready, u, v, d))
        if out:
            os.write(self.fd, b"".join(out))  # (a blocking pipe: a host that stopped reading stalls the emulator, as a full USB would)
            self.rows += len(out)
        return len(out)

    def ball(self, act: str, msg: dict) -> dict | None:
        """The world's hand: host/world.py ball on the inner plant (no runner: none of these four schedules)."""
        from host import world  # noqa: PLC0415

        if act not in BALL_ACTS:
            raise ValueError(f"ball {act!r}: one of {BALL_ACTS}")
        return world.ball(self.plant, None, self.rng, act, msg)


def parse_ball(line: str) -> tuple[str, dict]:
    """`ball <act> [json]` -> (act, msg)."""
    parts = line.split(maxsplit=2)
    return parts[1], json.loads(parts[2]) if len(parts) > 2 else {}
