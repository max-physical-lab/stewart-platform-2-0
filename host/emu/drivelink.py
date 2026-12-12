"""A SERVO42D (hw/drive.py Drive, or a view of a bank's arrays: the MuJoCo plant's) as the firmware's CAN bus meets it: every
command it is sent is noted, its reads are whole encoder counts (the real 0x31/0x35 quantize; the C core can only see counts),
and it can be given the faults the real drives have shown. A fault is an attribute (the pty emulator sets them by name, host/emu/emulator.py):

    mute      a request (read, settings) is not answered; F5 and the power frames still act: a drive whose replies stopped
    supplied  False: its supply is off, or has not come up yet (the bench's dark start, a motor supply cut): F3, F5, F7, zero and clear change nothing
              (hw/drive.py is a drive that has power; here none has). `fault <leg> mute off` is "a supply that came by another way": it sets it
    frozen_f5 an F5 does not move it: on, untripped, deaf to F5, reads still answered (the silent hang of bench 2026-11-25,
              recoverable only by Release + Enable)
    trip()    the stall guard fired: disabled, shaft free, 0x39 frozen, latched until 0x3D
    lose_enable()  the enable dropped without a word (what the firmware then sees: F5s that bring no motion)
    restart()  the drive restarted where its shaft stands: its 0x31 reads 0 there, the shaft does not move (a supply cut); its next 0x92 is the count's zero again
    turn(k)    its count is k whole turns off, the shaft does not move. Its reads and its F5 targets are in that count alike, as on the drive (one
               coordinate: an F5 to where it reads does not move it, #680). Put on a drive that is off it stays past a 0x92: it stands for the G474
               taking the wrong turn at boot (the CONFIG window's error). Put on an enabled drive it is a relabel of the live count, gone at its next
               0x92 as on a real drive (else the G474, which takes its count for 0 then, drives the leg a whole turn into the linkage)

Everything else is forwarded to the drive, so code written for the drive can use a link in its place."""

from __future__ import annotations

import math


from .record import Record

Q = 16384 / (2 * math.pi)  # absAxis counts per motor rad


def qz(x: float) -> float:
    return math.floor(x * Q + 0.5) / Q


class DriveLink:
    def __init__(self, leg: int, log: Record, drive):
        object.__setattr__(self, "_d", drive)
        self.leg, self.log, self.mute, self.frozen_f5 = leg, log, False, False
        self.supplied = True  # False: no supply reaches it (world.motor, the dark start): the frames it is sent are noted and change nothing (#522)
        self.powering = False  # between its supply coming on and its power-up's end (power_up, powered)
        self.count_off = 0.0  # rad: the 0x31 read's offset from the shaft that a 0x92 does not take away (turn on a drive that is off)
        self.live_off = 0.0  # rad: the same, put on an enabled drive: a 0x92 (or a restart) takes it away

    def __getattr__(self, name):  # (only what this class does not have)
        if name == "_d":  # (unpickling: asked before the state is back)
            raise AttributeError(name)
        return getattr(self._d, name)

    def __setstate__(self, d: dict) -> None:  # (its __setattr__ forwards to the drive: the state goes in as it was)
        self.__dict__.update(d)

    def __setattr__(self, name, value) -> None:
        if name in ("leg", "log", "mute", "frozen_f5", "supplied", "count_off", "live_off", "powering") or name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._d, name, value)

    def read_pos(self) -> float:
        if self.powering:  # (its raw single-turn angle, whatever 0x92 it was sent: bench 12-11)
            return qz(self._d.read_abs())
        return qz(self._d.read_pos() + self.count_off + self.live_off)

    def read_abs(self) -> float:
        return (math.floor(self._d.read_abs() * Q + 0.5) % 16384) / Q

    def f5(self, t, target, speed_rpm, acc):
        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
        if self.supplied and not self.frozen_f5:
            self._d.f5(t, target - self.count_off - self.live_off, speed_rpm, acc)  # (the target is in the count the reads are: turn)

    def f3(self, t, on):
        self.log.append((t, self.leg, "f3", on))
        if self.supplied:
            self._d.f3(t, on)

    def f7(self, t):
        self.log.append((t, self.leg, "f7"))
        if self.supplied:
            self._d.f7(t)

    def zero(self, t):
        self.log.append((t, self.leg, "zero"))
        if self.supplied:
            self.live_off = 0.0
            self._d.zero(t)

    def clear(self, t):
        self.log.append((t, self.leg, "clear"))
        if self.supplied:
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

    def power_up(self) -> None:
        """Its supply came on: until its power-up ends (`powered`) its 0x31 reads its raw single-turn angle and a 0x92 changes nothing it reads."""
        self.powering = True

    def powered(self, th: float) -> None:
        """Its power-up ends (bench 2026-12-11: 2.48 s after the supply, 1.45 s after it first said enabled): its power-up state is loaded over
        whatever it was sent meanwhile: its count 0 where the shaft stands, and enabled, holding there (an F3 0 it took before is undone)."""
        self.powering = False
        self.restart()
        self._d.found_enabled(th)

    def restart(self) -> None:
        """The drive restarted where its shaft stands: its 0x31 reads 0 there (bench 2026-11-28: a supply cut). The shaft does not move."""
        self.live_off = 0.0
        self._d.zero_at, self._d.delta = self._d.theta, 0.0  # (the drive model's own zero, hw/drive.py read_pos: its next 0x92 moves it as any other)

    def turn(self, k: int) -> None:
        """The count is k whole turns off: one turn of the count is 2 pi motor rad, the crank's TURN (gear 16). The shaft does not move."""
        if self._d.enabled:
            self.live_off += k * 2 * math.pi
        else:
            self.count_off += k * 2 * math.pi
