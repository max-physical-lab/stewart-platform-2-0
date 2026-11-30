"""Host, simulated machine and camera on one clock (the MuJoCo plant's).

Each plant step: due events, then the host's tick if due (its crank
angles go to the machine on this step: F5 at the first step at or after each
tick), the step, and the frames that reached the host. The real machine runs
the same host against the wall clock; here the plant's clock is the only one.
With a `link` (host/usb.py, the live session) the host ticks on the PC's
jittered schedule, its crank angles reach the machine over the USB pipe and
it reads the status the G474 last sent that is in; without one (lumped
runs, validation) as above: at once, the machine's now.
`advance` hands the plant the steps nothing outside it is due on (no
disturbance, host tick, link frame, firmware wake, bus frame, read slot or
camera frame: each `due` as `step` checks it), to step in its own loop
(balance/stepper.py), and steps the others here.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Protocol

from .host import Host

if TYPE_CHECKING:
    from balance.plant import Plant

    from .machine import Status


class Stepped(Protocol):
    """The machine a Runner steps (host/emu/cmachine.py CMachine; host/machine.py SimMachine): the host's side and the plant's."""

    plant: Plant

    @property
    def t(self) -> float: ...

    def send(self, q, t: float | None = None) -> None: ...

    def status(self) -> Status: ...

    def pre_step(self) -> None: ...

    def post_step(self) -> None: ...

    def idle_until(self) -> tuple: ...

    def idled(self, wake: float) -> None: ...


class Runner:
    def __init__(self, host: Host, machine: Stepped, sensor=None, events=(), link=None):
        self.host, self.machine, self.sensor, self.link = host, machine, sensor, link
        self.next = machine.t  # the next host tick, s
        self.scheduled = machine.t  # with a link: the tick the PC's timer is set for
        self.events: list = []  # [(t, fn(plant))], by time: disturbances
        self.bound = False  # the link bound to the machine (host/usb.py bind: the kernel's arrays)
        self.on_tick: list = []  # fn(plant) after each host tick, on its step (False: it ends): host/disturb.py samples here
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
        if link is not None and not self.bound:  # (here: a test's spy on m.send comes after the runner)
            self.bound = True
            link.bind(m)
        if p.t >= self.next - 1e-12:
            if self.on_tick:  # a Python entry the tick makes anyway, before it (the setpoint it reads is the last tick's)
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
        while self.t <= end:  # a step something is due on, then the plant's own after it, in one run
            self._pre_host()
            if not self._idle(end, force=2):  # its link and firmware the kernel's, as on its own steps; else here
                self._pre_fw()
                self._idle(end, force=1)
            self._post()

    def _idle(self, end: float, force: int = 0) -> bool:
        """The plant's own steps up to the first one something else is due on (`force` 1: the first
        step this one, its work before it done: one kernel call with the steps after it; the work
        after it, `_post`, is due only when the limits stop the run there; 2: the same with the
        step's link and firmware work the kernel's, none done if any of it is not). -> any step."""
        link, cam, s0 = self.link, self.sensor, self.machine.plant.s
        t_fw, s_fw, fw = self.machine.idle_until()
        ring = None if link is None or fw is None else link.ring  # the kernel pumps it while the firmware is on
        ring = ring if ring is not None and ring.arm() else None
        if force == 2 and (fw is None or link is not None and ring is None and self.t >= link.wake):
            return False  # (the firmware the Python's, or a link due the kernel does not pump)
        pre = min(t_fw, self.next - 1e-12, self.events[0][0] if self.events else math.inf,
                  math.inf if link is None or ring is not None else link.wake)
        post, ready = (math.inf, math.inf) if cam is None else cam.idle_until()
        wake = self.machine.plant.run(s_post=s_fw, pre=pre, end=end, post=post, ready=ready, fw=fw, force=force,
                                      link=None if ring is None else ring.arrays)
        if fw is not None and wake is not None:
            self.machine.idled(wake)
        return self.machine.plant.s != s0
