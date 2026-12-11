"""A SERVO42D (hw/drive.py Drive, or a view of a bank's arrays: the MuJoCo plant's) as the firmware's CAN bus meets it: every
command it is sent is noted, its reads are whole encoder counts (the real 0x31/0x35 quantize; the C core can only see counts),
and it can be given the faults the real drives have shown. A fault is an attribute (the pty emulator sets them by name, host/emu/emulator.py):

    mute      a request (read, settings) is not answered; F5 and the power frames still act: a drive whose replies stopped
    frozen_f5 an F5 does not move it: on, untripped, deaf to F5, reads still answered (the silent hang of bench 2026-11-25,
              recoverable only by Release + Enable)
    trip()    the stall guard fired: disabled, shaft free, 0x39 frozen, latched until 0x3D
    lose_enable()  the enable dropped without a word (what the firmware then sees: F5s that bring no motion)
    restart()  the drive restarted where its shaft stands: its 0x31 reads 0 there, the shaft does not move (a supply cut); its next 0x92 is the count's zero again
    turn(k)    its count is k whole turns off, the shaft does not move (the CONFIG window's whole-turn error, put on the counter)

Everything else is forwarded to the drive, so code written for the drive can use a link in its place."""

from __future__ import annotations

import math

from hw.drive import SERVICE

from .record import Record

Q = 16384 / (2 * math.pi)  # absAxis counts per motor rad


def qz(x: float) -> float:
    return math.floor(x * Q + 0.5) / Q


class DriveLink:
    def __init__(self, leg: int, log: Record, drive):
        object.__setattr__(self, "_d", drive)
        self.leg, self.log, self.mute, self.frozen_f5 = leg, log, False, False
        self.count_off = 0.0  # rad: the 0x31 read's offset from the shaft that a 0x92 does not take away (turn: the firmware's whole-turn error)
        self.restart_off = 0.0  # rad: the one a restart left (its count began at 0 away from the drive model's zero), gone at the next 0x92

    def __getattr__(self, name):  # (only what this class does not have)
        if name == "_d":  # (unpickling: asked before the state is back)
            raise AttributeError(name)
        return getattr(self._d, name)

    def __setstate__(self, d: dict) -> None:  # (its __setattr__ forwards to the drive: the state goes in as it was)
        self.__dict__.update(d)

    def __setattr__(self, name, value) -> None:
        if name in ("leg", "log", "mute", "frozen_f5", "count_off", "restart_off") or name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._d, name, value)

    def read_pos(self) -> float:
        return qz(self._d.read_pos() + self.count_off + self.restart_off)

    def read_abs(self) -> float:
        return (math.floor(self._d.read_abs() * Q + 0.5) % 16384) / Q

    def f5(self, t, target, speed_rpm, acc):
        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
        if not self.frozen_f5:
            self._d.f5(t, target, speed_rpm, acc)

    def f3(self, t, on):
        self.log.append((t, self.leg, "f3", on))
        self._d.f3(t, on)

    def f7(self, t):
        self.log.append((t, self.leg, "f7"))
        self._d.f7(t)

    def zero(self, t):
        self.log.append((t, self.leg, "zero"))
        self._d.zero(t)
        self._d._send(t, SERVICE, self._zeroed)  # (served right behind it: the count is zero where the drive took the 0x92)

    def _zeroed(self, th: float) -> None:
        if not self._d.tripped:  # (a tripped drive does not take a 0x92: hw/drive.py zero)
            self.restart_off = 0.0

    def clear(self, t):
        self.log.append((t, self.leg, "clear"))
        self._d.clear(t)

    def request(self, t, fn):
        self.log.append((t, self.leg, "request"))
        if not self.mute:
            self._d.request(t, fn)

    def set_stall(self, t, err, time, fn=None):
        self.log.append((t, self.leg, "set_stall", err, time))
        if not self.mute:
            self._d.set_stall(t, err, time, fn)

    def set_silence(self, t, silence, fn=None):
        self.log.append((t, self.leg, "set_silence", silence))
        if not self.mute:
            self._d.set_silence(t, silence, fn)

    # ---- faults ----
    def trip(self) -> None:
        """The stall guard fired now (hw/drive.py: the lag frozen for 0x39, latched until 0x3D)."""
        d = self._d
        d.frozen = d.read_err()
        d.enabled, d.tripped = False, True

    def lose_enable(self) -> None:
        self._d.enabled = False

    def restart(self) -> None:
        """The drive restarted where its shaft stands: its 0x31 reads 0 there (bench 2026-11-28: a supply cut). The shaft does not move."""
        self.restart_off = -self._d.read_pos()

    def turn(self, k: int) -> None:
        """The count is k whole turns off: one turn of the count is 2 pi motor rad, the crank's TURN (gear 16). The shaft does not move."""
        self.count_off += k * 2 * math.pi
