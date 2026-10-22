"""What the parts' contacts cost a physics step (balance/plant.py on
web/assets/stewart.xml): µs per mj_step, timed around mj_step alone, in two
runs a learner sees — the balancer catching a golf drop (balance/scenarios.py
"drop"), and the machine unpowered from pose 0, falling onto its stops (the
contact check's case, balance/contacts.py) — as built (every proxy against
every other, twin/proxies.py), with none of them (the ball's own contacts
kept), and with every contact off. No breakdown by kind (frame, same leg,
cross leg): an exclude acts on weld groups (a mount is welded to the plate,
a drive's proxies to the world), so it cannot drop one kind alone.

    uv run python -m balance.stepcost [--repeat 3]

A variant clears the proxies' bit (twin/proxies.py DYN) in the MjSpec before it compiles. Each
run is made once untimed first (the balancer's lag is measured once, on
its own plant); the best of `repeat` timed runs is kept (noise only adds).
"""

from __future__ import annotations

import argparse
import time

import mujoco

from twin.proxies import DYN

from .plant import Plant
from .scenarios import NAMED, run

class Timed:
    """While active: every plant's model built with the parts' contacts only if
    `parts` (and every contact off unless `contacts`), and
    mj_step timed, its contacts counted. Its plants step in Python
    (Plant(fast=False)): the kernel calls mj_step past the bindings."""

    def __init__(self, parts: bool = True, contacts: bool = True):
        self.parts, self.contacts, self.s, self.n, self.ncon = parts, contacts, 0.0, 0, 0

    def __enter__(self):
        real, load, timed = mujoco.mj_step, mujoco.MjSpec.from_file, self
        self.real, self.load, self.init = real, load, (init := Plant.__init__)

        def plain(plant, *a, **k):
            init(plant, *a, **{**k, "fast": False})

        def from_file(path, *a, **k):
            spec = load(path, *a, **k)
            for g in spec.geoms if not timed.parts else []:
                g.contype, g.conaffinity = g.contype & ~DYN, g.conaffinity & ~DYN
            if not timed.contacts:
                spec.option.disableflags |= mujoco.mjtDisableBit.mjDSBL_CONTACT
            return spec

        def step(m, d):
            t0 = time.perf_counter()
            real(m, d)
            timed.s += time.perf_counter() - t0
            timed.n += 1
            timed.ncon += d.ncon

        mujoco.mj_step = step
        setattr(mujoco.MjSpec, "from_file", from_file)  # noqa: B010 — a patch of a method, not a use of it
        setattr(Plant, "__init__", plain)  # noqa: B010 — a patch of a method, not a use of it
        return self

    def __exit__(self, *_):
        mujoco.mj_step = self.real
        setattr(mujoco.MjSpec, "from_file", self.load)  # noqa: B010 — a patch of a method, not a use of it
        setattr(Plant, "__init__", self.init)  # noqa: B010 — a patch of a method, not a use of it

    def us(self) -> float:
        return 1e6 * self.s / self.n


def drop():
    run(NAMED["drop"], "golf", duration=1.5)


def fall():
    p = Plant(ball=None, powered=False)
    for _ in range(int(1.0 / p.m.opt.timestep)):
        p.step()


VARIANTS = [("as built", True, True), ("no part contacts", False, True), ("contacts off", False, False)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=3)
    a = ap.parse_args()
    m = Plant(ball=None).m
    px = sum(m.geom(i).name.startswith("px_") for i in range(m.ngeom))
    print(f"stewart.xml: {px} proxies, {len(m.exclude_signature)} excluded body pairs, {m.ngeom} geoms, "
          f"timestep {m.opt.timestep * 1e3:g} ms")
    for name, f in (("golf drop, balanced", drop), ("unpowered fall from pose 0", fall)):
        print(name)
        f()
        for label, parts, contacts in VARIANTS:
            best = None
            for _ in range(a.repeat):
                with Timed(parts, contacts) as t:
                    f()
                best = t if best is None or t.us() < best.us() else best
            if best is None:
                raise ValueError("--repeat must be at least 1")
            print(f"  {label:<18} {best.us():7.1f} µs/step, {best.ncon / best.n:5.1f} contacts/step ({best.n} steps)",
                  flush=True)


if __name__ == "__main__":
    main()
