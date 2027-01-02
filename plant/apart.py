"""A plant whose machine touches nothing of itself, simulated without the search for such contacts: over half of mj_step's CPU time at
home (1 600 contact proxies, twin/proxies.py), and the same bits, since MuJoCo would find none.

For a run that drives the machine inside its certified motion space, where no part meets another (host/safety/guard.py). The ball meets
the plate, the parts and the table as ever: only the proxies' bit for each other (twin/proxies.py DYN) is taken away.

That nothing touches is checked, not assumed: `tick` (a Runner's `on_tick`) searches on a copy of the plant's state every EVERY host ticks
and raises Touching at the first contact (a touch that begins and ends between two searches passes unseen). A run that may touch keeps MuJoCo's own search: no Apart."""

from __future__ import annotations

import mujoco

from plant.plant import Plant
from twin.proxies import DYN

EVERY = 8  # host ticks between two searches: 10 ms at 800 Hz


class Touching(RuntimeError):
    """Two of the machine's parts meet in a run that does not simulate their contact."""


class Apart:
    def __init__(self, p: Plant) -> None:
        m = p.m
        self.p, self.d, self.ticks = p, mujoco.MjData(m), 0
        self.bits = (m.geom_contype, m.geom_conaffinity, m.body_contype, m.body_conaffinity, p.world.px[1][:, 1:])
        self.dyn = [x & DYN for x in self.bits]
        self.search(False)

    def search(self, on: bool) -> None:
        """MuJoCo's own search for the parts' contacts with each other: on, or off. (px: the bodies' bits as the ball's coming
        and going writes them, plant/hit.py parts.)"""
        for x, dyn in zip(self.bits, self.dyn, strict=True):
            x[:] &= ~DYN
            if on:
                x[:] |= dyn

    def meeting(self, margin: float = 0.0) -> tuple[str, str] | None:
        """Two parts that meet, or are within `margin` (m) of it, where the plant stands now; None: none."""
        m, d = self.p.m, self.d
        d.qpos[:] = self.p.d.qpos
        mujoco.mj_kinematics(m, d)
        simulated = bool((m.geom_contype & self.dyn[0]).any())
        kept = m.geom_margin.copy()
        self.search(True)
        m.geom_margin[self.dyn[0] != 0] += margin
        try:
            mujoco.mj_collision(m, d)
        finally:
            m.geom_margin[:] = kept
            self.search(simulated)
        for c in d.contact:
            a, b = int(c.geom1), int(c.geom2)
            if self.dyn[0][a] and self.dyn[0][b]:
                return m.geom(a).name, m.geom(b).name
        return None

    def look(self) -> None:
        """Touching if two parts meet where the plant stands now."""
        if pair := self.meeting():
            raise Touching(f"{pair[0]} touches {pair[1]} at {self.p.t:.3f} s: this run needs its contacts simulated")

    def tick(self, _plant=None) -> None:
        if self.ticks % EVERY == 0:
            self.look()
        self.ticks += 1
