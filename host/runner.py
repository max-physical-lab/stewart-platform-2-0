"""Host, simulated machine and camera on one clock (the MuJoCo plant's).

Each plant step: due disturbances, then the host's tick if due (its crank
angles go to the machine on this step: F5 at the first step at or after each
tick), the step, and the frames that reached the host. The real machine runs
the same host against the wall clock; here the plant's clock is the only one.
With a `link` (host/usb.py, the live session) the host ticks on the PC's
jittered schedule, its crank angles reach the machine over the USB pipe and
it reads the status the G474 last sent that is in; without one (lumped
runs, validation) as above: at once, the machine's now.
"""

from __future__ import annotations

from .host import Host
from .machine import SimMachine


class Runner:
    def __init__(self, host: Host, machine: SimMachine, sensor=None, events=(), link=None):
        self.host, self.machine, self.sensor, self.link = host, machine, sensor, link
        self.next = machine.t  # the next host tick, s
        self.scheduled = machine.t  # with a link: the tick the PC's timer is set for
        self.events: list = []  # [(t, fn(plant))], by time: disturbances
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
                m.send(self.host.tick(p.t, m.status()))
            else:
                self.scheduled += 1 / self.host.rate
                self.next = link.tick(self.scheduled, p.t)
                link.down.put(p.t, self.host.tick(p.t, link.read(p.t)))
                link.wake = min(link.wake, link.down.next)
        if link is not None and p.t >= link.wake:
            link.pump(p.t, m)
        m.step()
        if self.sensor:
            for f in self.sensor.update():
                self.host.frame(f)

    def advance(self, t_end: float) -> None:
        """Step until the clock passes t_end (s)."""
        while self.t <= t_end + 1e-12:
            self.step()
