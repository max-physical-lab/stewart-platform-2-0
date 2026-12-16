"""The hidden truth of a simulated bring-up (`--sim`): the machine the steps measure without being told what it is.

The same pattern as the tests (tests/test_ident_*.py, ident/validate.py `hidden`): a World (encoder zero error per leg, a
drive off the fitted one, a late camera, the marker camera's offset), plus what only a whole bring-up touches: how the
drives are wired (address -> leg, sign of +q), the ball's law and the wall. Saved beside the calibration (`truth JSON`) so
`ident.dryrun` can say how close each recovered number came; a `--real` run never has one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from core import durable
from hw.camera import CameraSpec

from .sim import World

BALL_NAMES = ("golf", "pingpong", "tennis")
WALL = {"distance": 0.30, "azimuth": 270.0}  # the wall's setup: where the tape says it stands


@dataclass
class Truth:
    seed: int
    case: str
    world: World
    perm: tuple  # address a drives leg perm[a]
    sign: tuple  # +q on address a turns that leg by sign[a]
    ball: dict = field(default_factory=dict)  # name -> {"e": × the nominal law's e(v_n), "mu": × its friction}
    wall: dict = field(default_factory=dict)  # distance m, azimuth deg, e, mu: where it really stands, what it is
    tape: dict = field(default_factory=dict)  # distance m, azimuth deg: what the human's tape and eye read of it

    def to_json(self) -> dict:
        w = self.world
        return {
            "seed": self.seed,
            "case": self.case,
            "perm": list(self.perm),
            "sign": list(self.sign),
            "ball": self.ball,
            "wall": self.wall,
            "tape": self.tape,
            "world": {
                "zero": w.zero.tolist(),
                "servo": w.servo,
                "j0": w.j0,
                "latency": w.camera.latency,
                "noise_px": w.camera.noise_px,
                "noise_d_px": w.camera.noise_d_px,
                "cam": None if w.cam is None else np.asarray(w.cam).tolist(),
                "ball": w.ball,
            },
        }

    @classmethod
    def from_json(cls, d: dict) -> Truth:
        w = d["world"]
        world = World(
            ball=w["ball"],
            zero=np.array(w["zero"]),
            seed=d["seed"],
            servo=w["servo"],
            j0=w["j0"],
            camera=CameraSpec(latency=w["latency"], noise_px=w["noise_px"], noise_d_px=w["noise_d_px"]),
            cam=None if w["cam"] is None else np.array(w["cam"]),
        )
        return cls(d["seed"], d["case"], world, tuple(d["perm"]), tuple(d["sign"]), d["ball"], d["wall"], d["tape"])

    def save(self, path) -> None:
        durable.replace_file(Path(path), json.dumps(self.to_json(), indent=1).encode())

    @classmethod
    def load(cls, path) -> Truth:
        return cls.from_json(json.loads(Path(path).read_text()))


def draw(seed: int = 0, case: str = "mix", latency: float = 0.025) -> Truth:
    """A machine: validate.py's hidden drive `case` (zero error N(0, 0.02 rad), a drive off the fit), a late camera, the marker
    camera's offset (eye σ 1.7 mm, turn σ 0.6°, f σ 0.3 %, principal point 0–10 px: docs/bringup.md §4.1's hidden offsets),
    the wiring (a random permutation and signs), balls and a wall off the nominal ones."""
    from .validate import hidden  # lazy: defers cv2/numba/scipy

    w = hidden(case, seed)
    rng = np.random.default_rng([seed, 41])
    cam = np.r_[rng.normal(0, 1.7, 3), rng.normal(0, 0.6, 3), rng.normal(0, 0.003), rng.uniform(-10, 10, 2)]
    w.camera = CameraSpec(latency=latency, noise_px=float(rng.uniform(0.3, 0.6)), noise_d_px=0.8)
    w.cam = cam
    balls = {n: {"e": float(rng.uniform(0.95, 1.05)), "mu": float(rng.uniform(0.5, 1.5))} for n in BALL_NAMES}
    wall = {
        "distance": WALL["distance"] + float(rng.uniform(-5, 5)) * 1e-3,
        "azimuth": WALL["azimuth"] + float(rng.uniform(-1, 1)),
        "e": float(rng.uniform(0.95, 1.05)) * 0.75,
        "mu": float(rng.uniform(0.7, 1.3)) * 0.6,
    }
    tape = {
        "distance": wall["distance"] + float(rng.normal(0, 2)) * 1e-3,
        "azimuth": wall["azimuth"] + float(rng.normal(0, 0.5)),
    }
    return Truth(
        seed,
        case,
        w,
        tuple(int(i) for i in rng.permutation(6)),
        tuple(int(s) for s in rng.choice([-1, 1], 6)),
        balls,
        wall,
        tape,
    )
