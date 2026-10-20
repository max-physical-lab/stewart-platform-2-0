"""The G474's boot (docs/hardware/controller-g474.md §6 steps 2–3): a mixin of
host/firmware.py G474. Each drive, the drives side by side, one request out
at a time (C2), each step on the last one's reply:
  0x00·0x9D  read back what 0x9D holds (3 bytes; its answer 7);
  0x9D       written only if it differs (C4: a flash write, its reply
             ~5.4 ms after it is sent, the drive deaf meanwhile; 7 bytes);
  0x98       the silence stop (6 bytes; written every boot: ASSUMED not
             kept, unlike 0x9D);
  0x35       the single-turn angle → the motor angle at the landing pose
             (the turn from the calibration's landing window) → 0x92 there:
             its origin. Then off once every drive has one.
A request given up on is asked again in the drive's read slot (MISSES in a
row fault, host/firmware.py). Not modeled: the other settings of step 2
(0x82, 0x83, 0x96, 0x95, 0x4A, 0x01; their frames cost bus and tick time
only) and step 1's scan.
"""

from __future__ import annotations

import math

import numpy as np

from balance.servo import RPM, RPM_MAX

from .fwbase import FwBase

STALL_MARGIN = 3  # 0x9D's error over the steady lag at the cap (servo42d-model L6: ≥ 3×)


def stall_err(kp: float, tick: float, rpm: float = RPM_MAX) -> float:
    """0x9D's error (rad, motor shaft): STALL_MARGIN × the steady lag running at
    the cap `rpm` with F5 acc = 0 — the speed loop's ω/KP behind the reference,
    plus the F5 staircase's half step ω·tick/2 — up to a whole degree."""
    w = rpm * RPM
    return math.radians(math.ceil(math.degrees(STALL_MARGIN * w * (1 / kp + tick / 2))))


# 0x9D (servo42d-model §6): stall_err at the servo.json fit's KP and the G474's
# 800 Hz F5 timer, 129° (3 × 42.7°; tests/test_rpm_cap.py keeps it equal) — the
# bench's start value 23° tripped past ~1350 RPM sustained, inside the 2500 cap.
# BENCH: verify under load at 24 V (servo42d-model L6: the normal max lag, × 3).
STALL_ERR, STALL_TIME = math.radians(129), 0.202
SILENCE = 0.3026  # s, 0x98 (§6 step 2)
STEPS = ("stall?", "stall", "silence", "origin")  # a drive's boot steps, in order; past the last: booted
REWRITES = 3  # 0x9D writes given up on before the boot fails (as MISSES, host/firmware.py)


class Boot(FwBase):
    boot_sent: bool  # the first request is out (G474.__init__ sets it False)

    def _boot(self) -> None:
        self.boot_sent = True
        for i in range(self.p.n):
            self._boot_step(i)

    def _boot_step(self, i: int) -> None:
        """Ask drive i its boot step (nothing if a request is out)."""
        step = STEPS[self.boot[i]]
        if step == "stall?":
            self._request(i, lambda dv: dv.stall_config(), lambda v, t: self._stall_read(i, v), ask=3, answer=7)
        elif step == "stall":
            self._request(i, lambda dv: None, lambda v, t: self._next_step(i), ask=7, answer=3,
                          write=lambda dv, ta, fn: dv.set_stall(ta, STALL_ERR, STALL_TIME, fn))
        elif step == "silence":
            self._request(i, lambda dv: None, lambda v, t: self._next_step(i), ask=6, answer=3,
                          write=lambda dv, ta, fn: dv.set_silence(ta, SILENCE, fn))
        else:  # 0x35 at its landing pose
            self._request(i, lambda dv: dv.read_abs(), lambda a, t: self._origin(i, a, t))

    def _boot_retry(self, i: int) -> None:
        """Drive i's read slot while booting: its step asked again if the last
        was given up on; a 0x9D write from its read back (C4: no blind write)."""
        if np.isnan(self.asked[i]) and STEPS[self.boot[i]] == "stall":
            self.boot[i], self.rewrites[i] = 0, self.rewrites[i] + 1
            if self.rewrites[i] >= REWRITES:  # it answers reads, never the write: as a drive that is silent
                self._fail(f"leg {i}: 0x9D write unanswered {REWRITES}× (§6)")
                return
        self._boot_step(i)

    def _stall_read(self, i: int, held) -> None:
        self.boot[i] += 1 + bool(np.allclose(held, (STALL_ERR, STALL_TIME)))  # already so: no write (C4)
        self._boot_step(i)

    def _next_step(self, i: int) -> None:
        self.boot[i] += 1
        self._boot_step(i)

    def _origin(self, i: int, a: float, t: float) -> None:
        """0x35 → the motor angle mod 2π; the turn from the landing window; then
        0x92 there (at rest on its stop: where the 0x35 was read)."""
        cal = self.cal
        assert cal is not None  # a cold boot has the calibration (G474.__init__)
        m = (a - cal.abs_zero[i] + math.pi) % (2 * math.pi) - math.pi
        m += 2 * math.pi * round((self.N * cal.land[i] - m) / (2 * math.pi))
        self.t_read[i], self.q[i], self.qd[i] = t, m / self.N, 0.0  # the crank then; no motion yet
        self._zero_here(i, read=False)
        self.boot[i] = len(STEPS)
        self.booted.add(i)
        if len(self.booted) == self.p.n and self.state == "booting":  # a fault meanwhile stays one
            self.state = "off"
