"""One SERVO42D as the bench found it (docs/hardware/servo42d-model.md): the
fitted vFOC cascade (balance/servo.py) inside the drive's own logic. What
the firmware (host/machine.py) and the physics (balance/plant.py) see.

Commands reach the drive after its command delay (`td`, CAN + tick phase),
in order. Units: motor shaft rad, rad/s, s.
- F5 (`f5`): absolute target in the drive's command coordinates. Ignored
  while disabled.
- F3 (`f3`): enable / disable. Disabling while running is refused (§2: the
  shaft is moving or not at its target). Enabling holds the current position:
  the reference jumps there, and the lag it drops shifts the command
  coordinates (§5, Δ: "清落後"), unreadable.
- F7 (`f7`): brake to a stop in ~0.1 s (§2), then hold there.
- 0x92 (`zero`): the read coordinates start here (0x31 = 0) and Δ = 0.
- 0x3D (`clear`): only after a stall trip; re-enabled as by 0x9D's own
  1.32 s timer (prot §3).
Monitors, set by the firmware at boot (0 = off):
- 0x9D stall: |0x39| > `stall_err` for `stall_time` in a row → disabled,
  the shaft free (§6); re-enabled by itself 1.32 s later at its position
  (Δ shifts by the lag it drops).
- 0x98 silence: no frame for this drive for `silence` s → hard stop at
  the current position, still enabled; the interrupted F5 is dropped (§6).
Reads (immediate here; the firmware schedules them): 0x31 position in the
read coordinates, 0x35 the single-turn absolute angle (independent of 0x92
and Δ), 0x39 the reference's lead over the shaft, 0x3E tripped.
A disabled drive puts out no torque: the shaft is driven by the load alone
(plus the placeholder detent and friction of balance/plant.py).
"""

from __future__ import annotations

import math
from collections import deque

from .servo import Servo

REENABLE = 1.32  # s after a stall trip (prot §3)
BRAKE = 0.1  # s, F7 to a stop (id3 §2)
AT_TARGET = 200 / 65535 * 2 * math.pi  # rad, the 0x95 band: |target − θ| inside it counts as at rest
STILL = 1.0 * 2 * math.pi / 60  # rad/s: slower than 1 RPM counts as at rest


class Drive:
    def __init__(self, p: dict, td: float | None = None, abs0: float = 0.0):
        self.servo = Servo(p, 0.0, 0.0)  # its delay is the drive's, below
        self.td = p["td"] if td is None else td
        self.abs0 = abs0  # rad: the magnet's angle at home (0x35 = (θ + abs0) mod 2π)
        self.queue: deque = deque()  # (t due, fn(θ, ω)) commands in flight
        self.enabled, self.tripped, self.stopped = False, False, False
        self.read_zero = 0.0  # θ where 0x31 reads 0
        self.delta = 0.0  # command coords + read_zero + delta = physical target
        self.stall_err, self.stall_time, self.silence = 0.0, 0.0, 0.0
        self.over_since = None  # t |0x39| went over stall_err
        self.reenable_at = None
        self.heard = 0.0  # t of the last frame for this drive
        self.theta = self.omega = 0.0  # the shaft at the last step
        self.refused = 0  # F3 0 refused while running (a firmware bug if it happens)

    # ---- commands: in flight for td ----
    def _send(self, t: float, fn) -> None:
        self.queue.append((t + self.td, fn))
        self.heard = t + self.td

    def f5(self, t: float, target: float, speed_rpm: float, acc: int) -> None:
        def run(th, om):
            if self.enabled:
                self.stopped = False
                self.servo.command(-math.inf, target + self.read_zero + self.delta, speed_rpm, acc)
        self._send(t, run)

    def f3(self, t: float, on: bool) -> None:
        self._send(t, lambda th, om: self._enable(th) if on else self._disable(th, om))

    def f7(self, t: float) -> None:
        def run(th, om):
            if self.enabled:
                sv = self.servo
                sv.r, sv.rd, sv.v = th, om, max(abs(om), STILL)
                sv.slew = max(abs(om), STILL) / BRAKE
                sv.target = th + om * BRAKE / 2  # constant deceleration to rest in BRAKE
        self._send(t, run)

    def zero(self, t: float) -> None:
        def run(th, om):
            self.read_zero, self.delta = th, 0.0
        self._send(t, run)

    def clear(self, t: float) -> None:
        self._send(t, lambda th, om: self._enable(th) if self.tripped else None)

    def configure(self, t: float, stall_err: float, stall_time: float, silence: float) -> None:
        """0x9D (motor rad, s) and 0x98 (s); 0 turns one off."""
        def run(th, om):
            self.stall_err, self.stall_time, self.silence = stall_err, stall_time, silence
        self._send(t, run)

    def poll(self, t: float) -> None:
        """A read request: a frame for this drive (feeds 0x98)."""
        self.heard = t + self.td

    # ---- state changes ----
    def _hold_here(self, th: float) -> float:
        """Reference to the shaft, no motion; the lag dropped (rad)."""
        sv, lag = self.servo, self.servo.target - th
        sv.queue.clear()
        sv.target = sv.r = th
        sv.rd, sv.v, sv.slew = 0.0, math.inf, math.inf
        return lag

    def _enable(self, th: float) -> None:
        if self.enabled:
            return
        self.delta -= self._hold_here(th)  # the numbers it was told now mean here (§5)
        self.enabled, self.tripped, self.stopped, self.reenable_at, self.over_since = True, False, False, None, None

    def _disable(self, th: float, om: float) -> None:
        if not self.enabled:
            return
        if abs(om) > STILL or abs(self.servo.target - th) > AT_TARGET:
            self.refused += 1  # running: F3 0 is refused (§2)
            return
        self.enabled = False

    def _trip(self, t: float) -> None:
        self.enabled, self.tripped, self.reenable_at = False, True, t + REENABLE

    # ---- reads ----
    def read_pos(self) -> float:
        """0x31: the shaft in the read coordinates."""
        return self.theta - self.read_zero

    def read_abs(self) -> float:
        """0x35 mod 16384: the shaft's single-turn absolute angle, [0, 2π)."""
        return (self.theta + self.abs0) % (2 * math.pi)

    def read_err(self) -> float:
        """0x39: the reference's lead over the shaft."""
        return self.servo.r - self.theta

    # ---- one DT step ----
    def step(self, t: float, theta: float, omega: float) -> float:
        """The drive at time t on the shaft (θ, ω) -> α_cmd (0: no torque)."""
        self.theta, self.omega = theta, omega
        while self.queue and self.queue[0][0] <= t:
            self.queue.popleft()[1](theta, omega)
        if self.tripped and self.reenable_at is not None and t >= self.reenable_at:
            self._enable(theta)
        if not self.enabled:
            return 0.0
        if self.silence and not self.stopped and t - self.heard > self.silence:
            self._hold_here(theta)  # 0x98: hard stop, still enabled
            self.stopped = True
        a = self.servo.step(t, theta, omega)
        if self.stall_err and abs(self.servo.r - theta) > self.stall_err:
            self.over_since = t if self.over_since is None else self.over_since
            if t - self.over_since >= self.stall_time:
                self._trip(t)
                return 0.0
        else:
            self.over_since = None
        return a
