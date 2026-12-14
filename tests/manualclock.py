"""`ManualClock`: the link's clock (host/link/linkio.py `Clock`) on a monotonic time the test moves by hand, so `now()` is `t`."""

from __future__ import annotations

from host.link.linkio import Clock


class ManualClock(Clock):
    def __init__(self, t: float = 0.0) -> None:
        self.t = 0.0  # (the segment starts at 0, so link time is `t`)
        super().__init__(mono=lambda: self.t)
        self.t = t

    def sleep(self, dt: float) -> None:
        self.t += dt  # (nobody else moves this time: the product's sleep would wait for ever)

    def __call__(self) -> float:
        return self.now()  # (for what takes a time function: a lease, an inbox's age)
