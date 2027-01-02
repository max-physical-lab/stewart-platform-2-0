"""A plant whose machine touches nothing of itself, simulated without the search for such contacts: over half of mj_step's CPU time at
home (1 600 contact proxies, twin/proxies.py), and the same bits, since MuJoCo would find none.

For a run that drives the machine inside its certified motion space, where no part meets another (host/safety/guard.py). The ball meets
the plate, the parts and the table as ever: only the proxies' bit for each other (twin/proxies.py DYN) is taken away.

That nothing touches is checked, not assumed: `tick` (a Runner's `on_tick`) searches on a copy of the plant's state every EVERY host ticks
and raises Touching at the first contact (a touch that begins and ends between two searches passes unseen). A run that may touch keeps MuJoCo's own search: no Apart."""

from __future__ import annotations

import mujoco
import numpy as np

from plant.plant import Plant
from twin.proxies import DYN

EVERY = 8  # host ticks between two searches: 10 ms at 800 Hz


class Touching(RuntimeError):
    """Two of the machine's parts meet in a run that does not simulate their contact."""


class Apart:
    def __init__(self, p: Plant) -> None:
        m = p.m
        self.p, self.d, self.ticks = p, mujoco.MjData(m), 0
        self.on = np.ones(m.ngeom, bool)
        self.bits = (m.geom_contype, m.geom_conaffinity, m.body_contype, m.body_conaffinity, p.world.px[1][:, 1:])
        self.dyn = [x & DYN for x in self.bits]
        self.search(False)

    def search(self, on: bool | np.ndarray) -> None:
        """MuJoCo's own search for the parts' contacts with each other: on for the geoms of `on` (a mask over them), for all, or
        for none. A pair is searched when both are on. (px: the bodies' bits as the ball's coming and going writes them,
        plant/hit.py parts.)"""
        m = self.p.m
        geoms = np.broadcast_to(on, m.ngeom)
        bodies = np.zeros(m.nbody, bool)
        bodies[m.geom_bodyid[geoms]] = True
        px = bodies[self.p.world.px[1][:, 0], None]
        for x, dyn, mask in zip(self.bits, self.dyn, (geoms, geoms, bodies, bodies, px), strict=True):
            x[:] = (x & ~DYN) | np.where(mask, dyn, 0)
        self.on = geoms.copy()

    def pairs(self, margin: float = 0.0) -> list[tuple[int, int]]:
        """The parts' geoms that meet, or are within `margin` (m) of it, where the plant stands now."""
        m, d = self.p.m, self.d
        d.qpos[:] = self.p.d.qpos
        mujoco.mj_kinematics(m, d)
        before, kept = self.on, m.geom_margin.copy()
        self.search(True)
        m.geom_margin[self.dyn[0] != 0] += margin / 2  # (a pair is taken within the sum of its two)
        try:
            mujoco.mj_collision(m, d)
        finally:
            m.geom_margin[:] = kept
            self.search(before)
        found = ((int(c.geom1), int(c.geom2)) for c in d.contact)
        return [(a, b) for a, b in found if self.dyn[0][a] and self.dyn[0][b]]

    def look(self) -> None:
        """Touching if two parts meet where the plant stands now."""
        if pairs := self.pairs():
            a, b = (self.p.m.geom(g).name for g in pairs[0])
            raise Touching(f"{a} touches {b} at {self.p.t:.3f} s: this run needs its contacts simulated")

    def tick(self, _plant=None) -> None:
        if self.ticks % EVERY == 0:
            self.look()
        self.ticks += 1
