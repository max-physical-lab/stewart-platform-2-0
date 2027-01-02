"""A SERVO42D (hw/drive.py Drive, or a view of a bank's arrays: the MuJoCo plant's) as the firmware's CAN bus meets it: every
command it is sent is noted, its reads are whole encoder counts (the real 0x31/0x35 quantize; the C core can only see counts),
it is in one supply state (`supply`, below: what it takes in each is TAKES), and it can be given the faults the real drives have shown. A fault is an
attribute (the pty emulator sets them by name, host/emu/emulator.py):

    mute      a request (read, settings) is not answered; F5 and the power frames still act: a drive whose replies stopped
    frozen_f5 an F5 does not move it: on, untripped, deaf to F5, reads still answered (the silent hang of bench 2026-11-25,
              recoverable only by Release + Enable)
    one_phase its next so many enables (F3 1) leave it one phase only (hw/drive.py), each until the F3 0 after it: on, untripped, following a
              fast move and stuck in a slow one (#341)
    trip()    the stall guard fired: disabled, shaft free, 0x39 frozen, latched until 0x3D
    lose_enable()  the enable dropped without a word (what the firmware then sees: F5s that bring no motion)
    restart()  the drive restarted where its shaft stands: its 0x31 reads 0 there, the shaft does not move (a supply cut); its next 0x92 is the count's zero again
    turn(k)    its count is k whole turns off, the shaft does not move. Its reads and its F5 targets are in that count alike, as on the drive (one
               coordinate: an F5 to where it reads does not move it, #680). Put on a drive that is off it stays past a 0x92: it stands for the G474
               taking the wrong turn at boot (the CONFIG window's error). Put on an enabled drive it is a relabel of the live count, gone at its next
               0x92 as on a real drive (else the G474, which takes its count for 0 then, drives the leg a whole turn into the linkage)

The supply state goes DARK (`cut`) -> STARTING (`answers`) -> READY (`powered`), at the bench's times (host/emu/world.py motor); `fed` is READY at once.

Everything else is forwarded to the drive, so code written for the drive can use a link in its place."""

from __future__ import annotations

import math
from enum import Enum

import numpy as np

from hwc.motor.fwcfg import const
from hw.drive import PHASE_PAIRS

from .record import Record

ABS_AXIS = int(const("ABS_AXIS"))  # absAxis counts per motor turn (firmware/g474/core/fw_cfg.h FW_ABS_AXIS)
Q = ABS_AXIS / (2 * math.pi)  # absAxis counts per motor rad


class Supply(Enum):
    DARK = "dark"  # no supply, or one that came on less than UP_ANSWER ago: it acknowledges no frame and answers none
    STARTING = "starting"  # it acknowledges and answers; its power-up has not ended
    READY = "ready"  # its power-up has ended


# What a drive takes in each state: the one table of it (#522). Outside it a frame is noted and changes nothing.
#   measured (bench 2026-12-11, docs/hardware/controller-g474.md, the SERVO42D's power-up): STARTING answers 0x3A, reads its raw single-turn angle, does not
#     take a 0x92, and an F3 0 reads back 0 until the power-up's end enables it again.
#   ASSUMED (not measured): STARTING takes no F5, F7, 0x3D and keeps no setting, though it answers the write as if it did. That is the strict side: the
#     firmware writes nothing before a power-up ends, and one that does must not come out right here.
TAKES: dict[Supply, frozenset[str]] = {
    Supply.DARK: frozenset(),
    Supply.STARTING: frozenset({"request", "f3"}),
    Supply.READY: frozenset({"request", "f3", "f5", "f7", "zero", "clear", "setting"}),
}


def qz(x: float) -> float:
    return math.floor(x * Q + 0.5) / Q


def abs_qz(x):
    """The single-turn absolute angle as the firmware reads it (0x35, rad in [0, 2π)): x (rad, a float or an array) to the nearest whole count,
    the count mod ABS_AXIS. The one quantizer: DriveLink.read_abs and board.homing_turns both use it, so a shaft within half a count of a turn
    boundary reads the same side in the readback and in the homing turn count (#835)."""
    return (np.floor(np.asarray(x, float) * Q + 0.5) % ABS_AXIS) / Q


class DriveLink:
    def __init__(self, leg: int, log: Record, drive):
        object.__setattr__(self, "_d", drive)
        self.leg = leg
        self.log = log
        self.mute = False
        self.frozen_f5 = False
        self.one_phase = 0
        self.supply = Supply.READY
        self.count_off = 0.0  # rad: the 0x31 read's offset from the shaft that a 0x92 to a drive that is off keeps (turn on such a drive)
        self.live_off = 0.0  # rad: the same, put on an enabled drive: a 0x92 (or a restart) takes it away

    def __getattr__(self, name):  # (only what this class does not have)
        if name == "_d":  # (unpickling: asked before the state is back)
            raise AttributeError(name)
        return getattr(self._d, name)

    def __setstate__(self, d: dict) -> None:  # (its __setattr__ forwards to the drive: the state goes in as it was)
        self.__dict__.update(d)

    def __setattr__(self, name, value) -> None:
        if name in (
            "leg",
            "log",
            "mute",
            "frozen_f5",
            "one_phase",
            "supply",
            "count_off",
            "live_off",
        ) or name.startswith("_"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._d, name, value)

    def takes(self, what: str) -> bool:
        return what in TAKES[self.supply]

    def read_pos(self) -> float:
        if self.supply is not Supply.READY:  # (its raw single-turn angle, whatever 0x92 it was sent: bench 12-11)
            return qz(self._d.read_abs())
        return qz(self._d.read_pos() + self.count_off + self.live_off)

    def read_abs(self) -> float:
        return float(abs_qz(self._d.read_abs()))

    def f5(self, t, target, speed_rpm, acc):
        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
        if self.takes("f5") and not self.frozen_f5:
            self._d.f5(
                t, target - self.count_off - self.live_off, speed_rpm, acc
            )  # (the target is in the count the reads are: turn)

    def f3(self, t, on):
        self.log.append((t, self.leg, "f3", on))
        if self.takes("f3"):
            if on and self.one_phase and not self._d.enabled and self._d.phase_next is None:
                self.one_phase -= 1  # (no torque a quarter of the way to the next such place from where the shaft stands: near, not at it)
                self._d.phase_next = self._d.theta + math.pi / PHASE_PAIRS / 4
            self._d.f3(t, on)

    def f7(self, t):
        self.log.append((t, self.leg, "f7"))
        if self.takes("f7"):
            self._d.f7(t)

    def zero(self, t):
        self.log.append((t, self.leg, "zero"))
        if self.takes("zero"):
            self.live_off = 0.0
            if self._d.enabled:  # (Enable's or a resync's 0x92, not the boot's: kept past it, the hold F5 that follows turns the shaft, #910)
                self.count_off = 0.0
            self._d.zero(t)

    def clear(self, t):
        self.log.append((t, self.leg, "clear"))
        if self.takes("clear"):
            self._d.clear(t)

    def request(self, t, fn):
        self.log.append((t, self.leg, "request"))
        if self._answering():
            self._d.request(t, fn)

    def _answering(self) -> bool:
        return not self.mute and self.takes("request")

    def set_stall(self, t, err, time, fn=None):
        self.log.append((t, self.leg, "set_stall", err, time))
        if self._answering():
            if self.takes("setting"):
                self._d.set_stall(t, err, time, fn)
            else:
                self._d.request(t, fn or (lambda ts: None))  # (answered, not kept)

    def set_silence(self, t, silence, fn=None):
        self.log.append((t, self.leg, "set_silence", silence))
        if self._answering():
            if self.takes("setting"):
                self._d.set_silence(t, silence, fn)
            else:
                self._d.request(t, fn or (lambda ts: None))

    # ---- the supply (host/emu/world.py motor) ----
    def cut(self) -> None:
        """Its supply is gone: not enabled, not tripped, no re-enable due (0x3D), and a `mute` (a drive whose replies stopped) is over: it starts anew."""
        self.supply, self.mute = Supply.DARK, False
        self._d.enabled = self._d.tripped = False
        self._d.reenable_at = None

    def answers(self) -> None:
        """Its supply has been on for UP_ANSWER: it is on the bus, its power-up under way."""
        self.supply = Supply.STARTING

    def powered(self, th: float) -> None:
        """Its power-up ends (bench 2026-12-11: 2.48 s after the supply, 1.45 s after it first said enabled): its power-up state is loaded over
        whatever it was sent meanwhile: its count 0 where the shaft stands, enabled, holding there (an F3 0 it took before is undone), and its 0x98 off (the
        manual's default; not kept over a supply cut: firmware/g474/core/fw_boot.c writes it every boot)."""
        self.supply = Supply.READY
        self.restart()
        self._d.silence = 0.0
        self._d.found_enabled(th)

    def fed(self) -> None:
        """A supply that came by another way (`fault <leg> mute off` on a dark drive): ready at once, disabled."""
        self.supply = Supply.READY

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
        self.live_off = 0.0
        self._d.zero_at, self._d.delta = (
            self._d.theta,
            0.0,
        )  # (the drive model's own zero, hw/drive.py read_pos: its next 0x92 moves it as any other)

    def turn(self, k: int) -> None:
        """The count is k whole turns off: one turn of the count is 2 pi motor rad, the crank's TURN (the gear's). The shaft does not move."""
        if self._d.enabled:
            self.live_off += k * 2 * math.pi
        else:
            self.count_off += k * 2 * math.pi
