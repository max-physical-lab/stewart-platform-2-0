"""From what the law asks for to what the plate does. `sim`: as the simulator's trial has it (a pure delay and the drives' lag: 12 ms in all). `real`: as REAL was measured on
12-25 (request to command 19 ms, request to tilt 26 ms): the host's tick, held between two (TICK), the daemon's filter (two poles at 135 rad/s), a pure delay, the drives' lag.
On REAL the host is told the daemon's setpoint, so its filter is given `told`, not what the law asked for."""
import math
from collections import deque
import numpy as np
from host.session.heard import STREAM_OMEGA

TICK = 7  # steps of 1/800 s: the host's tick on REAL, 8 to 9 ms


class Chain:
    def __init__(self, n, hz, lag, delay, real):
        self.u = deque([np.zeros(n)] * max(1, round(delay * hz)))
        self.q, self.told, self.plate = np.zeros(n), np.zeros(n), np.zeros(n)
        self.ks = 1 - math.exp(-STREAM_OMEGA / hz) if real else None
        self.kl = 1 - math.exp(-1 / hz / lag)

    def __call__(self, asked):
        """The plate a step on; `told` is the setpoint the drives were given."""
        if self.ks is None:
            self.told = np.array(asked, float)
        else:
            self.q = self.q + self.ks * (asked - self.q)
            self.told = self.told + self.ks * (self.q - self.told)
        self.u.append(self.told)
        self.plate = self.plate + self.kl * (self.u.popleft() - self.plate)
        return self.plate
