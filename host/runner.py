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

from .host import Host
from .machine import SimMachine


class Runner:
    def __init__(self, host: Host, machine: SimMachine, sensor=None, events=(), link=None):
        self.host, self.machine, self.sensor, self.link = host, machine, sensor, link
        self.next = machine.t  # the next host tick, s
        self.scheduled = machine.t  # with a link: the tick the PC's timer is set for
        self.events: list = []  # [(t, fn(plant))], by time: disturbances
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
        m, p = self.machine, self.machine.plant
        while self.events and self.events[0][0] <= p.t:
            self.events.pop(0)[1](p)
        link = self.link
        if p.t >= self.next - 1e-12:
            if link is None:
                self.next += 1 / self.host.rate
                m.send(self.host.tick(p.t, m.status()), p.t)
            else:
                self.scheduled += 1 / self.host.rate
                self.next = link.tick(self.scheduled, p.t)
                link.down.put(p.t, (self.host.tick(p.t, link.read(p.t)), p.t))
                link.wake = min(link.wake, link.down.next)
            if self.on_tick:  # a Python entry the tick makes anyway: nothing extra wakes the plant's own loop
                keep = [fn for fn in self.on_tick if fn(p) is not False]
                if len(keep) != len(self.on_tick):
                    self.on_tick = keep
        if link is not None and p.t >= link.wake:
            link.pump(p.t, m)
        m.step()
        if self.sensor:
            for f in self.sensor.update():
                self.host.frame(f)

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        end = t_end + 1e-12
        while self.t <= end:
            self._idle(end)
            if self.t <= end:
                self.step()

    def _idle(self, end: float) -> None:
        """The plant's own steps up to the first one something else is due on."""
        link, cam = self.link, self.sensor
        t_fw, s_fw, fw = self.machine.idle_until()
        pre = min(t_fw, self.next - 1e-12, self.events[0][0] if self.events else math.inf,
                  math.inf if link is None else link.wake)
        post, ready = (math.inf, math.inf) if cam is None else cam.idle_until()
        wake = self.machine.plant.run(s_post=s_fw, pre=pre, end=end, post=post, ready=ready, fw=fw)
        if fw is not None and wake is not None:
            self.machine.idled(wake)
