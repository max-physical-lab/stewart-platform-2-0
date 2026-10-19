"""The PC ↔ G474 USB link and the PC's own tick (docs/hardware/controller-g474.md
§5: the PC sends six crank angles every tick, the G474 its reads every F5
timer tick): what host/runner.py puts between the host and the machine in
the live session. Lumped runs (validation, scenarios) go without it, as
before: the host's frame reaches the firmware on its own step, the status
it reads is the machine's now.

Each way is one pipe, in order (a bulk endpoint): a frame sent at t arrives
at t + LATENCY (USB full speed: it waits for its 1 ms frame) and after the
one before it; now and then one is LATE (a PC that did not get to its
write: every frame behind it waits too) or lost (DROP). The PC's tick
fires TICK_JITTER (σ) off its schedule, now and then TICK_LATE behind it
(on the plant's 0.1 ms step grid: the σ shows as whole steps; a tick late
past the next one fires that one on the step after: no tick is skipped).
Every number is ASSUMED (nothing measured yet: the PC, its OS and the
G474's USB stack are not chosen). Seeded: `rng`. Random draws come in
blocks (no generator call per frame); nothing runs on a step with nothing
due (`wake`).
"""

from __future__ import annotations

import math
import os
from collections import deque

import numpy as np

from balance import usblink as L

LATENCY = (0.125e-3, 1.0e-3)  # s: least, + up to one 1 ms USB frame (ASSUMED)
LATE = (1e-3, 1e-3, 5e-3)  # per frame: probability, extra s from–to (ASSUMED: an OS hiccup)
DROP = 1e-4  # per frame: lost (ASSUMED; bulk retries on the wire: a write the PC's side drops, not the bus)
TICK_JITTER = 30e-6  # s, σ of the PC's tick about its schedule (ASSUMED)
TICK_LATE = (1e-3, 0.3e-3, 2e-3)  # per tick: probability, extra s from–to (ASSUMED)
BLOCK = 4096  # draws per refill


class Draws:
    """Uniform [0, 1) draws, a block at a time; the next block drawn ahead (U: two blocks, the
    plant's kernel draws on from it: balance/usblink.py; `k`, the draws used: lk[K])."""

    def __init__(self, rng: np.random.Generator, lk: np.ndarray | None = None):
        self.rng, self.lk = rng, np.zeros(L.NLK) if lk is None else lk
        self.U = np.concatenate([rng.random(BLOCK), rng.random(BLOCK)])

    def top_up(self) -> None:
        """A block used: the next one on (the generator's draws in their order either way)."""
        if self.lk[L.K] >= BLOCK:
            self.U[:BLOCK] = self.U[BLOCK:]
            self.U[BLOCK:] = self.rng.random(BLOCK)
            self.lk[L.K] -= BLOCK

    def __call__(self) -> float:
        self.top_up()
        k = int(self.lk[L.K])
        self.lk[L.K] = k + 1
        return float(self.U[k])


class Pipe:
    """One way of the link: frames in order, each LATENCY (+ LATE) after its send."""

    def __init__(self, u: Draws):
        self.u, self.q = u, deque()
        self.last = -math.inf  # the last frame's arrival: the next cannot pass it
        self.next = math.inf  # the first frame in flight arrives then
        self.sent = self.lost = self.late = 0

    def put(self, t: float, item) -> None:
        self.sent += 1
        if self.u() < DROP:
            self.lost += 1
            return
        a = t + LATENCY[0] + LATENCY[1] * self.u()
        if self.u() < LATE[0]:
            self.late += 1
            a += LATE[1] + (LATE[2] - LATE[1]) * self.u()
        self.last = max(self.last, a)
        self.q.append((self.last, item))
        self.next = self.q[0][0]

    def take(self, t: float) -> list:
        """The frames in by t, in order."""
        out = []
        while self.q and self.q[0][0] <= t:
            out.append(self.q.popleft()[1])
        self.next = self.q[0][0] if self.q else math.inf
        return out


class Link:
    """The PC's tick and the two pipes. `report` (period, first t): when the
    G474 sends its reads (its F5 timer); `status` the first it sent.
    Bound to a banked machine (`bind`: host/runner.py), the pipes are rings of
    arrays (host/usbring.py) the plant's kernel pumps while the firmware is on."""

    def __init__(self, rng: np.random.Generator, report: tuple[float, float], status):
        self.LK = np.zeros(L.NLK)
        self.u = Draws(rng, self.LK)
        self.down, self.up = Pipe(self.u), Pipe(self.u)
        self.period, self.report_t = report
        self.status = status  # the newest the host has
        self.ring = None  # bound: host/usbring.py Rings
        self.klink = os.environ.get("SP2_KLINK", "1") != "0"  # (as it was made: tests/test_klink.py)
        self._wake = min(self.report_t, self.down.next)

    def bind(self, machine) -> None:
        """Its pipes as the kernel's arrays, for a banked SimMachine whose `send` is its own (a test's
        spy keeps the Python pipes); SP2_KLINK=0: Python pumps them (the reference)."""
        from .usbring import Rings, bindable  # noqa: PLC0415

        if self.ring is None and self.klink and bindable(self, machine):
            self.ring = Rings(self, machine)

    @property
    def wake(self) -> float:
        return self._wake if self.ring is None else self.ring.wake()

    @wake.setter
    def wake(self, t: float) -> None:
        self._wake = t

    def tick(self, scheduled: float, last: float) -> float:
        """When the PC's tick scheduled at `scheduled` runs (after the one at `last`)."""
        g = math.sqrt(-2 * math.log(1 - self.u())) * math.cos(2 * math.pi * self.u())  # normal (Box–Muller)
        t = scheduled + TICK_JITTER * g
        if self.u() < TICK_LATE[0]:
            t += TICK_LATE[1] + (TICK_LATE[2] - TICK_LATE[1]) * self.u()
        return max(t, last + 1e-6)

    def send(self, t: float, q, tag: float) -> None:
        """The host's frame (q for host time tag) onto the down pipe at t."""
        if self.ring is not None:
            self.ring.send(t, q, tag)
            return
        self.down.put(t, (q, tag))
        self._wake = min(self._wake, self.down.next)

    def pump(self, t: float, machine) -> None:
        """At t: the PC's frames that are in go to the machine; its report, if due, onto the wire."""
        if self.ring is not None:
            self.ring.pump(t, machine)
            return
        for q, tag in self.down.take(t):
            machine.send(q, tag)
        if t >= self.report_t:
            self.report_t += self.period
            self.up.put(t, machine.status())
        self._wake = min(self.report_t, self.down.next)

    def read(self, t: float):
        """The newest status in by t (the host's view of the machine)."""
        if self.ring is not None:
            return self.ring.read(t)
        for st in self.up.take(t):
            self.status = st
        return self.status
