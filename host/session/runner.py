"""Host, simulated machine and camera on one clock (the MuJoCo plant's).

Each plant step: due events, then the host's tick if due (its crank
angles go to the machine on this step: F5 at the first step at or after each
tick), the step, and the frames that reached the host. The real machine runs
the same host against the wall clock; here the plant's clock is the only one.
With a `link` (host/link/usb.py, the live session) the host ticks on the PC's
jittered schedule, its crank angles reach the machine over the USB pipe and
it reads the status the G474 last sent that is in; without one (lumped
runs, validation) as above: at once, the machine's now.
`advance` hands the plant the steps nothing outside it is due on (no
disturbance, host tick, link frame, firmware wake, bus frame or camera
frame: each `due` as `step` checks it), to step in its own loop
(plant/stepbind.py), and steps the others here.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Protocol

import numpy as np

from host.machine.machine import MachineView
from host.session.host import Host

if TYPE_CHECKING:
    from plant.plant import Plant


class Stepped(MachineView, Protocol):
    """The machine a Runner steps (host/emu/cmachine.py CMachine, host/shadow/machine.py's): the machine's view (host/machine/machine.py)
    plus the plant's side."""

    plant: Plant

    @property
    def t(self) -> float: ...

    def send(self, q: np.ndarray, t: float | None = None) -> None: ...

    def pre_step(self) -> None: ...

    def post_step(self) -> None: ...

    def idle_until(self) -> float: ...  # nothing of the machine's is due before then (its firmware's wake, a bus frame)


class Runner:
    def __init__(self, host: Host, machine: Stepped, sensor=None, events=(), link=None):
        self.host = host
        self.machine = machine
        self.sensor = sensor
        self.link = link
        self.next = machine.t  # the next host tick, s
        self.scheduled = machine.t  # with a link: the tick the PC's timer is set for
        self.events: list = []  # [(t, fn(plant))], by time: disturbances
        self.on_tick: list = []  # fn(plant) after each host tick, on its step (False: it ends): host/world/disturb.py samples here
        for t, fn in events:
            self.at(t, fn)

    @property
    def t(self) -> float:
        return self.machine.t

    def at(self, t: float, fn) -> None:
        """Run fn(plant) at the first step at or after t."""
        self.events.append((t, fn))
        self.events.sort(key=lambda e: e[0])

    def step(self) -> None:
        self._pre()
        self.machine.plant.step()
        self._post()

    def _pre(self) -> None:
        """A step's work before its plant step: the disturbances, the host's tick, the link, the
        firmware's (`step`)."""
        self._pre_host()
        self._pre_fw()

    def _pre_host(self) -> None:
        """`_pre`'s disturbances and host tick."""
        m, p = self.machine, self.machine.plant
        while self.events and self.events[0][0] <= p.t:
            self.events.pop(0)[1](p)
        link = self.link
        if p.t >= self.next - 1e-12:
            if (
                self.on_tick
            ):  # a Python entry the tick makes anyway, before it (the setpoint it reads is the last tick's)
                keep = [fn for fn in self.on_tick if fn(p) is not False]
                if len(keep) != len(self.on_tick):
                    self.on_tick = keep
            if link is None:
                self.next += 1 / self.host.rate
                m.send(self.host.tick(p.t, m.status()), p.t)
            else:
                self.scheduled += 1 / self.host.rate
                self.next = link.tick(self.scheduled, p.t)
                link.send(p.t, self.host.tick(p.t, link.read(p.t)), p.t)

    def _pre_fw(self) -> None:
        """`_pre`'s link and firmware."""
        m, p, link = self.machine, self.machine.plant, self.link
        if link is not None and p.t >= link.wake:
            link.pump(p.t, m)
        m.pre_step()

    def _post(self) -> None:
        """After it: the firmware's reads, the camera's frames."""
        self.machine.post_step()
        if self.sensor:
            for f in self.sensor.update():
                self.host.frame(f)

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        end = t_end + 1e-12
        if not self.machine.plant.batches:
            while self.t <= end:
                self.step()
            return
        self._idle(end)
        while self.t <= end:  # a step something is due on (its work here), then the plant's own after it, in one run
            self._pre_host()
            self._pre_fw()
            self._idle(end, force=1)
            self._post()

    def _idle(self, end: float, force: int = 0) -> None:
        """The plant's own steps up to the first one something else is due on (`force` 1: the first
        step this one, its work before it done: one kernel call with the steps after it; the work
        after it, `_post`, is due only when the limits stop the run there)."""
        link, cam = self.link, self.sensor
        pre = min(
            self.machine.idle_until(),
            self.next - 1e-12,
            self.events[0][0] if self.events else math.inf,
            math.inf if link is None else link.wake,
        )
        post, ready = (math.inf, math.inf) if cam is None else cam.idle_until()
        self.machine.plant.run(pre=pre, end=end, post=post, ready=ready, force=force)
