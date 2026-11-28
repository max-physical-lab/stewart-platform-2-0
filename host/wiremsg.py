"""The wire's vocabulary (host/wire.py has the format and the codec): the message dataclasses, the type codes, the enums and
limits both ends agree on, and the CONFIG crc. Plain data: no encoding here."""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from .machine import Status


N = 6
NONE_US = -(2 ** 63)  # "none": a time that is not known (Status NaN)
MAX_TEXT = 200
T_TARGET, T_POWER, T_CONFIG, T_ORIGIN, T_STATUS, T_REPLY, T_HEALTH = 0x01, 0x02, 0x03, 0x04, 0x81, 0x82, 0x83
NO_TURN = -(2 ** 15)  # ORIGIN: this leg's turn is left as it is
ACTIONS = ("enable", "release", "stop", "clear", "reboot")  # the code is the index + 1; host/fwpower.py has the first four
LEG_ACTIONS = ("reboot",)  # the actions that carry a leg index
CURRENT_MIN, CURRENT_MAX, CURRENT_DEFAULT = 100, 3000, 3000  # mA: the drive's working current (42D max 3000: servo42d/04 0x83); the default is what the flash holds
RESETS = ("power", "pin", "software", "watchdog", "lowpower")  # fw_reset (firmware/g474/core/fw_app.h): why the chip came up; power = power-on or brown-out (one flag), watchdog = IWDG/WWDG
QOK_ALL = 0x3F  # STATUS.qok when every leg's q is valid
QREF_MAX = 41 * 2 * math.pi / 16  # CONFIG q_ref: within (host/calib.py MAX_TURNS + 1) turns of 22.5 deg, what fw_config_ref accepts
# host/firmware.py STATES and the drives' states (tests/test_wire.py pins them to the firmware's)
STATES = ("booting", "off", "enabling", "on", "stopped", "fault", "clearing")
DRIVES = ("on", "off", "tripped", "clearing")


@dataclass(frozen=True)
class Target:
    tag: float  # s, the host clock
    q: np.ndarray  # crank rad, (6,)


@dataclass(frozen=True)
class PowerCmd:
    seq: int
    action: str
    leg: int | None = None  # reboot only: which drive


@dataclass(frozen=True)
class ConfigCmd:
    seq: int
    addr: tuple
    sign: tuple
    turns: tuple
    current: tuple = (CURRENT_DEFAULT,) * 6  # mA per leg
    q_ref: tuple | None = None  # wire rev 2: per leg (float | None) the crank angle the host last saw it at rest at (rad, the G474's frame): a boot picks the
    # leg's whole turn nearest it. None: no reference (the legacy frame, byte for byte). Not part of the CRC: it is a hint for the next boot, not the wiring.

    def __post_init__(self):
        if self.q_ref is not None and all(x is None for x in self.q_ref):
            object.__setattr__(self, "q_ref", None)

    @property
    def crc(self) -> int:
        return config_crc(self.addr, self.sign, self.turns, self.current)


@dataclass(frozen=True)
class OriginCmd:
    seq: int
    turns: tuple  # per leg: the whole crank turn to set, or NO_TURN


@dataclass(frozen=True)
class StatusMsg:
    seq: int
    status: "Status"
    fw: int = 0
    cfg: int = 0
    tgt: int = 0  # TARGET frames the G474 has applied (mod 2**16)
    ack: int = 0  # seq of the last POWER/CONFIG it processed
    qok: int = QOK_ALL  # bit i: leg i's q is valid

    @property
    def bad_legs(self) -> list[int]:
        return [i for i in range(N) if not self.qok >> i & 1]


@dataclass(frozen=True)
class HealthMsg:
    """The G474's health counters (10 Hz, fw_wire_health): lifetime since boot, low 32 bits; tec / rec: each CAN bus's TEC / REC now."""
    seq: int
    f5_deferred: int
    f5_clipped: int
    stray: int
    bad_crc: int
    tx_refused: int
    tec: tuple
    rec: tuple
    asks: tuple
    misses: tuple
    skips: tuple
    slips: tuple
    giveups: tuple
    reset: int | None = None  # why the chip came up (RESETS index), latched at boot; None: a frame of the older layout, which has none
    up_ms: int | None = None  # ms since boot (wraps at 49 d); a value below the last frame's is a reboot
    turns: tuple | None = None  # the whole turns each leg's last origin took (a continuity pick may differ from CONFIG's); None: an older layout
    turns_crc: int | None = None  # config_crc with those turns: what STATUS.cfg becomes once the host makes them its own (ORIGIN)


@dataclass(frozen=True)
class Reply:
    seq: int
    ok: bool
    text: str = ""



def config_crc(addr, sign, turns, current=(CURRENT_DEFAULT,) * 6) -> int:
    return zlib.crc32(struct.pack("<6B6b6h6H", *addr, *sign, *turns, *current)) & 0xFFFFFFFF
