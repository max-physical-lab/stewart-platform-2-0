"""What the contact pairs cost a physics step (balance/plant.py on
web/assets/stewart.xml): µs per mj_step, timed around mj_step alone, in two
runs a learner sees — the balancer catching a golf drop (balance/scenarios.py
"drop"), and the machine unpowered from pose 0, falling onto its stops (the
contact survey's case, balance/contacts.py) — with the survey's declared
pairs, with each kind of them alone (frame, same leg, cross leg), with none
of them (the ball's own contacts kept), and with every contact off.

    uv run python -m balance.stepcost [--repeat 3]

A variant deletes the other pairs from the MjSpec before it compiles. Each
run is made once untimed first (the balancer's lag is measured once, on
its own plant); the best of `repeat` timed runs is kept (noise only adds).
"""

from __future__ import annotations

import argparse
import re
import threading
import time

import mujoco

from .plant import Plant
from .scenarios import NAMED, run

def kind(a: str, b: str) -> str:
    """A declared pair's kind by its geoms: frame (one part off the legs: the
    plate's pieces px_top_plate.N, the cover), same leg, cross leg (px_<part><leg>,
    a piece of one px_<part><leg>.N)."""
    legs = [re.search(r"[a-z_](\d)$", re.sub(r"\.\d+$", "", g)) for g in (a, b)]
    if not all(legs):
        return "frame"
    return "same leg" if legs[0].group(1) == legs[1].group(1) else "cross leg"


class Timed:
    """While active: every plant's model built with only the pairs `keep`
    (kind -> bool) accepts (and every contact off unless `contacts`), and
    mj_step timed, its contacts counted — on this thread only (a host's
    plant stepping on another passes through untimed). Its plants step in
    Python (Plant(fast=False)): the kernel calls mj_step past the bindings."""

    def __init__(self, keep, contacts: bool = True):
        self.keep, self.contacts, self.s, self.n, self.ncon = keep, contacts, 0.0, 0, 0

    def __enter__(self):
        real, load, timed, me = mujoco.mj_step, mujoco.MjSpec.from_file, self, threading.get_ident()
        self.real, self.load, self.init = real, load, (init := Plant.__init__)

        def plain(plant, *a, **k):
            init(plant, *a, **({**k, "fast": False} if threading.get_ident() == me else k))

        def from_file(path, *a, **k):
            spec = load(path, *a, **k)
            if threading.get_ident() != me:
                return spec
            for p in [p for p in spec.pairs if not timed.keep(kind(p.geomname1, p.geomname2))]:
                spec.delete(p)
            if not timed.contacts:
                spec.option.disableflags |= mujoco.mjtDisableBit.mjDSBL_CONTACT
            return spec

        def step(m, d):
            if threading.get_ident() != me:
                return real(m, d)
            t0 = time.perf_counter()
            real(m, d)
            timed.s += time.perf_counter() - t0
            timed.n += 1
            timed.ncon += d.ncon

        mujoco.mj_step, mujoco.MjSpec.from_file, Plant.__init__ = step, from_file, plain
        return self

    def __exit__(self, *_):
        mujoco.mj_step, mujoco.MjSpec.from_file, Plant.__init__ = self.real, self.load, self.init

    def us(self) -> float:
        return 1e6 * self.s / self.n


def drop():
    run(NAMED["drop"], "golf", duration=1.5)


def fall():
    p = Plant(ball=None, powered=False)
    for _ in range(int(1.0 / p.m.opt.timestep)):
        p.step()


VARIANTS = [("declared pairs", lambda k: True, True), ("frame only", lambda k: k == "frame", True),
            ("same leg only", lambda k: k == "same leg", True), ("cross leg only", lambda k: k == "cross leg", True),
            ("no declared pairs", lambda k: False, True), ("contacts off", lambda k: False, False)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=3)
    a = ap.parse_args()
    m = Plant(ball=None).m
    kinds = [kind(m.geom(int(m.pair_geom1[n])).name, m.geom(int(m.pair_geom2[n])).name) for n in range(m.npair)]
    print(f"stewart.xml: {m.npair} declared pairs ({', '.join(f'{k} {kinds.count(k)}' for k in sorted(set(kinds)))}), "
          f"{m.ngeom} geoms, timestep {m.opt.timestep * 1e3:g} ms")
    for name, f in (("golf drop, balanced", drop), ("unpowered fall from pose 0", fall)):
        print(name)
        f()
        for label, keep, contacts in VARIANTS:
            best = None
            for _ in range(a.repeat):
                with Timed(keep, contacts) as t:
                    f()
                best = t if best is None or t.us() < best.us() else best
            print(f"  {label:<18} {best.us():7.1f} µs/step, {best.ncon / best.n:5.1f} contacts/step ({best.n} steps)",
                  flush=True)


if __name__ == "__main__":
    main()
