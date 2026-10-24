"""Where the Catch episodes start: the frontier's throws (catching/frontier.py `release`), and the curriculum over them.

A throw: let go `h` mm above the plate top, moving `vh` mm/s sideways at ψ degrees from the outward radial at the
landing point (r, φ) from the plate's centre (ψ 180 inbound, 90 tangential), at the start from where a drag-free flight
of the fall's time √(2h/g) lands it there (the frontier's rows: docs/catching-frontier.md). A drop is vh 0.
The ball type is drawn too (golf, ping-pong); the episode's other draws (e, μ, e_x, camera, level, drive) are
rl/dr.py's.

`Throws` is the sampler and the curriculum over vh: STAGES widen the throw (vh, h, r) and the hidden level error's
share; the stage advances when the success rate over the last WINDOW episodes of it passes ADVANCE, and every
episode draws from stages ≤ the current (the last `MIX` share from the hardest, the rest rehearsing: no forgetting).
`Cases` replays given throws in order (a benchmark's, rl/catchfid.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

G = 9810.0  # mm/s²
BALLS = ("golf", "pingpong")


@dataclass(frozen=True)
class Stage:
    name: str
    vh: tuple[float, float]  # mm/s
    h: tuple[float, float]  # mm above the plate top
    r: tuple[float, float]  # mm from the centre at the landing point
    level: float  # × the drawn hidden level error (rl/dr.py level_deg)
    psi: tuple[float, float] = (0.0, 360.0)  # deg from the outward radial (180 inbound)


STAGES = (
    Stage("drop-low", (0.0, 0.0), (30.0, 100.0), (0.0, 40.0), 0.0),
    Stage("drop", (0.0, 0.0), (30.0, 1000.0), (0.0, 120.0), 1.0),
    Stage("vh500", (0.0, 500.0), (100.0, 2000.0), (0.0, 120.0), 1.0),
    Stage("vh1000", (0.0, 1000.0), (100.0, 2000.0), (0.0, 120.0), 1.0),
    Stage("vh1500", (0.0, 1500.0), (100.0, 2000.0), (0.0, 120.0), 1.0),
)
FAST_IN = Stage("vh1000-in", (750.0, 1000.0), (100.0, 2000.0), (0.0, 120.0), 1.0, (150.0, 210.0))  # the frontier's hard row's
# neighbourhood alone (rl/catchtrain.py --focus: the samples where the planner leaves room)
WINDOW, ADVANCE, MIX = 512, 0.6, 0.5


@dataclass
class Throw:
    """k throws: ball index (BALLS), plate-frame start xy (mm), height (mm above the plate top), world velocity (mm/s, x y
    z), the level error's scale, the stage each came from."""
    ball: np.ndarray
    xy: np.ndarray
    h: np.ndarray
    v: np.ndarray
    level: np.ndarray
    stage: np.ndarray


def release(r, phi, h, vh, psi) -> tuple[np.ndarray, np.ndarray]:
    """catching/frontier.py release, vectorized (phi, psi radians): (start xy, v xy), both (k, 2)."""
    land = np.stack([r * np.cos(phi), r * np.sin(phi)], -1)
    d = phi + psi
    v = vh[:, None] * np.stack([np.cos(d), np.sin(d)], -1)
    return land - v * np.sqrt(2 * h / G)[:, None], v


class Throws:
    def __init__(self, stage: int = 0, auto: bool = True, stages=STAGES):
        self.stages, self.stage, self.auto = stages, stage, auto
        self.win: list[list[bool]] = [[] for _ in stages]

    def sample(self, k: int, rng: np.random.Generator) -> Throw:
        hard = rng.uniform(size=k) < MIX
        st = np.where(hard, self.stage, rng.integers(0, self.stage + 1, k))
        rng_of = lambda f: np.array([f(s) for s in self.stages])[st]  # noqa: E731  (k, 2): each throw's stage's range
        vh_r, h_r, r_r = rng_of(lambda s: s.vh), rng_of(lambda s: s.h), rng_of(lambda s: s.r)
        vh = rng.uniform(vh_r[:, 0], vh_r[:, 1])
        h = np.exp(rng.uniform(np.log(h_r[:, 0]), np.log(h_r[:, 1])))
        r = np.sqrt(rng.uniform(r_r[:, 0] ** 2, r_r[:, 1] ** 2))
        ps = np.radians(rng_of(lambda s: s.psi))
        phi, psi = rng.uniform(0, 2 * np.pi, k), rng.uniform(ps[:, 0], ps[:, 1])
        xy, v = release(r, phi, h, vh, psi)
        return Throw(rng.integers(len(BALLS), size=k), xy, h, np.c_[v, np.zeros(k)], np.array([s.level for s in self.stages])[st], st)

    def report(self, stage: np.ndarray, success: np.ndarray) -> None:
        for s, ok in zip(stage.tolist(), success.tolist()):
            self.win[s].append(bool(ok))
        w = self.win[self.stage]
        if self.auto and len(w) >= WINDOW:
            if np.mean(w[-WINDOW:]) >= ADVANCE and self.stage + 1 < len(self.stages):
                self.stage += 1
            self.win[self.stage] = self.win[self.stage][-WINDOW:]


@dataclass
class Cases:
    """Throws given (one per env, in order; the env count must match); an episode that ends restarts the same one."""
    cases: list[dict] = field(default_factory=list)  # {ball, xy, h, v}

    def sample(self, k: int, rng: np.random.Generator, first: int = 0) -> Throw:
        del rng
        cs = [self.cases[(first + i) % len(self.cases)] for i in range(k)]
        return Throw(np.array([BALLS.index(c["ball"]) for c in cs]), np.array([c["xy"] for c in cs], float),
                     np.array([c["h"] for c in cs], float), np.array([[*c["v"][:2], 0.0] for c in cs], float),
                     np.ones(k), np.full(k, -1))

    def report(self, stage, success) -> None:
        pass
