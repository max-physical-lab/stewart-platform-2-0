"""The wire's vocabulary (host/link/wire.py has the format and the codec): the message dataclasses, the type codes, the enums and
limits both ends agree on, and the CONFIG crc. Plain data: no encoding here."""

from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from host.base.fwcfg import CORE, QOK_ALL, const, enum, STEWART
from hwc.serve.refused import Refused


@dataclass(frozen=True)
class Status:
    t: NDArray[np.float64]  # s, when each drive's encoder was read: G474 time (its TIM's; host/clock/model.py maps it)
    q: NDArray[np.float64]  # crank angles, rad (what the encoders say)
    state: str = "on"  # the firmware's (host/link/wire.py STATES)
    drives: tuple[str, ...] = ()  # each drive's: on, off, tripped, clearing
    fault: str | None = None
    clearable: bool = False  # a clear would take (stall trips only, or legs left tripped while off)
    now: float = math.nan  # G474 s when it went out
    off: float = math.nan  # G474 s − host tag: its least offset of the host's frames (fw_play.c; NaN: none yet)
    back: tuple[int, ...] | None = (
        None  # the legs whose drive is back: no crank angle, and the G474's heartbeat heard it lately (the STATUS flags, firmware/g474/core/fw_ping.c;
    )
    # the host acts on this and does not probe: host/served/realreprobe.py). None: this firmware has no heartbeat (the flags did not say), the legacy probe is the only way to know


N = STEWART.n  # the Stewart's; a codec that serves another machine is passed its fwcfg.MachineDef
NONE_US = -(2**63)  # "none": a time that is not known (Status NaN)
MAX_TEXT = 200
_WT = dict(enum("fw_wire.h", "WT_NONE", "WT_"))  # the message types (fw_wire.h)
T_TARGET, T_POWER, T_CONFIG, T_ORIGIN, T_STATUS, T_REPLY, T_HEALTH = (
    _WT[k] for k in ("target", "power", "config", "origin", "status", "reply", "health")
)
T_MOTION = _WT["motion"]  # the host's explicit request for a new motion: ends a host-silence hold (SC3, #1199)
T_AUX, T_AUXLINE = _WT["aux"], _WT["auxline"]  # the ESP32-C3 tunnel: a line down to it, a line up from it
T_FAN, T_FANST = _WT["fan"], _WT["fanst"]  # the cooling fan: a level down, the board's state up
FAN_LEVEL_MAX = int(
    const("FAN_LEVEL_MAX")
)  # a FAN's level is 0-FAN_LEVEL_MAX per mille of the fan's run window (the window itself is the machine's: machine.h FW_FAN_*)
FAN_QUERY = 0xFFFF  # a FAN with this level only asks (fw_fan.h FW_FAN_QUERY)
T_LIGHT, T_LIGHTST = _WT["light"], _WT["lightst"]  # the lamp: a duty down, the board's duty up
LIGHT_LEVEL_MAX = int(const("LIGHT_LEVEL_MAX"))  # a LIGHT's level is its duty per mille
LIGHT_QUERY = 0xFFFF  # a LIGHT with this level only asks (fw_wire.h FW_LIGHT_QUERY)
T_MPWR, T_MPWRST = (
    _WT["mpwr"],
    _WT["mpwrst"],
)  # the motor supply's switch (the 24 V to the drives, PE4): a level down, the board's state up
MPWR_OFF, MPWR_ON, MPWR_QUERY = (
    0,
    1,
    0xFF,
)  # an MPWR's level (fw_mpwr.h FW_MPWR_*; tests/test_fw_pins.py pins them to the header)
T_FDIAG = _WT["fdiag"]  # a follow fault's diagnosis up (FollowDiag, #1866)
DIAG_ENDS = tuple(n for n, _ in enum("fw_core.h", "DE_NONE", "DE_"))  # FollowDiag.end: the code is the index
DIAG_HOLDS = tuple(n for n, _ in enum("fw_core.h", "DH_NOT_HELD", "DH_"))  # FollowDiag.hold: the code is the index
NO_TURN = -(2**15)  # ORIGIN: this leg's turn is left as it is
ACTIONS = tuple(
    n for n, _ in enum("fw_core.h", "FW_POWER_ENABLE", "FW_POWER_")
)  # the code is the index + 1 (FW_POWER_*: the index)
LEG_ACTIONS = ("reboot",)  # the actions that carry a leg index
from host.base.currents import CURRENT_DEFAULT, CURRENT_MAX, CURRENT_MIN  # noqa: F401 — the working current's bounds (host/base/currents.py: the one source)

RESETS = tuple(
    n for n, _ in enum("fw_app.h", "FW_RESET_POWER", "FW_RESET_")
)  # why the chip came up; power = power-on or brown-out (one flag), watchdog = IWDG/WWDG
ST_PINGS = int(
    const("ST_PINGS", CORE / "fw_wire.h")
)  # STATUS flags bit: the G474 runs the drive heartbeat, bits ST_BACK_SHIFT + leg say which drives are back (fw_wire.h)
ST_BACK_SHIFT = int(const("ST_BACK_SHIFT", CORE / "fw_wire.h"))
AUX_NEVER = int(const("AUX_NEVER", CORE / "fw_aux.h"))
AUX_TEXT = int(
    const("AUX_TEXT", CORE / "fw_wire.h")
)  # an AUX / AUXLINE line body's bytes at most (fw_wire.h FW_AUX_TEXT)  # HEALTH aux age_ms: no good ESP32-C3 line since boot (fw_aux.h)
MAX_TURNS = int(
    const("MAX_TURNS")
)  # |whole turns| a CONFIG or ORIGIN may name (machine.h FW_MAX_TURNS; host/cal/calib.py re-exports it)
RATIO = 16  # the gearbox's ratio (rig JSON gearbox.ratio, built by twin/gearbox.py; tests/test_calib.py pins it to the rig). The host reads no build product at import
QREF_MAX = (
    (MAX_TURNS + 1) * 2 * math.pi / RATIO
)  # CONFIG q_ref: within MAX_TURNS + 1 turns of the crank, what fw_config_ref accepts
STATES = tuple(
    n for n, _ in enum("fw_core.h", "FW_BOOTING", "FW_")
)  # the firmware's states (fw_state), the code is the index
DRIVES = (
    "on",
    "off",
    "tripped",
    "clearing",
)  # the drives' (fw_dv's names in the wire's own order: fw_wire.c; tests/test_wire.py pins the names)
# The machine's power states in the firmware's own order (fw_state: firmware/g474/core/fw_core.h): the one vocabulary the page reads
# (web/control/gate/powerstate.js); tests/test_power_states.py pins them to the firmware and to tests/power_states.json.
POWER_STATES = ("booting", "off", "enabling", "on", "stopped", "fault", "clearing")
# Why a power action is refused while the cranks turn, in the firmware's words (fw_power.c at_rest): the host's own rule says the same, and the
# board's refusal is known by it (its reply carries no code).
MOVING = "the platform is moving (stop, let it come to rest)"


def board_refusal(words: str) -> ValueError:
    """The refusal the G474 answered in `words`: with the host rule's own code where the two say the same (`moving`)."""
    return Refused(words, code="moving") if words.endswith(MOVING) else ValueError(words)


@dataclass(frozen=True)
class Target:
    tag: float  # s, the host clock
    q: np.ndarray  # crank rad, by drive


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
    current: tuple = (CURRENT_DEFAULT,) * N  # mA per leg
    q_ref: tuple | None = (
        None  # wire rev 2: per leg (float | None) the crank angle the host last saw it at rest at (rad, the G474's frame): a boot picks the
    )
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
class AuxCmd:
    """A line for the ESP32-C3 (host/link/wire.py AUX): its body, printable ASCII without `$` or `*`; the G474 adds the rest."""

    seq: int
    text: str


@dataclass(frozen=True)
class FanCmd:
    """The cooling fan (host/link/wire.py FAN): set its level per mille of the run window (0 off), or ask (`level` FAN_QUERY); answered by a FanState."""

    seq: int
    level: int = FAN_QUERY


@dataclass(frozen=True)
class FanState:
    """The fan as the board has it (FANST, and HEALTH's fan tail): the level asked, the duty that level is, the duty on the pin now (the start-up kick's while
    it runs), all per mille (level of the window, the duties of the 25 kHz period). `seq` is the FanCmd's it answers (0 in a HEALTH frame)."""

    level: int
    pm: int
    duty: int
    kick: bool
    seq: int = 0


@dataclass(frozen=True)
class MotionCmd:
    """MOTION (host/link/wire.py): the host's explicit request for a new motion. It ends the G474's host-silence hold `epoch` names (HEALTH
    quiet's count) and nothing else does (SC3, #1199); answered by a Reply."""

    seq: int
    epoch: int


@dataclass(frozen=True)
class LightCmd:
    """The lamp (host/link/wire.py LIGHT): set its duty per mille (0 off), or ask (`level` LIGHT_QUERY); answered by a LightState."""

    seq: int
    level: int = LIGHT_QUERY


@dataclass(frozen=True)
class LightState:
    """The lamp as the board has it (LIGHTST): its duty per mille. `seq` is the LightCmd's it answers."""

    level: int
    seq: int = 0


@dataclass(frozen=True)
class MpwrCmd:
    """The motor supply's switch (host/link/wire.py MPWR): OFF, ON, or MPWR_QUERY to only ask; answered by an MpwrState (or a Reply that refuses it)."""

    seq: int
    level: int = MPWR_QUERY


@dataclass(frozen=True)
class MpwrState:
    """The motor supply as the board has it (MPWRST, and HEALTH's motor tail): `on`, `ms` since it last changed (saturated), `dwell_ms` the off-dwell left before
    it may go on (0 while on, or once passed). `seq` is the MpwrCmd's it answers (0 in a HEALTH frame)."""

    on: bool
    ms: int
    dwell_ms: int
    seq: int = 0


@dataclass(frozen=True)
class AuxLine:
    """A line from the ESP32-C3 that is not its heartbeat (AUXLINE): `seq` counts these lines on the G474, so a gap is one lost."""

    seq: int
    text: str


def aux_body_ok(text: str) -> bool:
    """`text` can be an AUX body: 1..AUX_TEXT printable ASCII characters, no `$` or `*` (fw_app.c aux_send says the same)."""
    return 0 < len(text) <= AUX_TEXT and all(" " <= c <= "~" and c not in "$*" for c in text)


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
    reset: int | None = (
        None  # why the chip came up (RESETS index), latched at boot; None: a frame of the older layout, which has none
    )
    up_ms: int | None = None  # ms since boot (wraps at 49 d); a value below the last frame's is a reboot
    turns: tuple | None = (
        None  # the whole turns each leg's last origin took (a continuity pick may differ from CONFIG's); None: an older layout
    )
    turns_crc: int | None = (
        None  # config_crc with those turns: what STATUS.cfg becomes once the host makes them its own (ORIGIN)
    )
    # the ESP32-C3 link on USART3 (firmware/g474/core/fw_aux.h): (bytes, good, bad, uart_err, gaps, last_seq, age_ms), age_ms
    # AUX_NEVER when no good ESP line came since boot; None: an older layout
    aux: tuple | None = None
    # the cooling fan now (fw_fan.h): its presence is the capability (a firmware without it sends the layouts before, None); needs the layouts above it
    fan: FanState | None = None
    # the motor supply now (fw_mpwr.h): the tail after the fan's; its presence is the capability (a firmware without it, None: the motor power verbs refuse)
    mpwr: MpwrState | None = None
    # the whole-turn ambiguity (wire rev 3): the tail after the motor's. Per leg: None, or the Δ (rad, residue ≡ reference + Δ mod one turn) of the
    # origin the G474 refused as ambiguous and has not taken since. The host names the legs from this field; the fault text is for people only.
    # None: a layout without the tail (the names are then unknown, and the host refuses the legs it cannot name, host/served/realturn.py).
    ambiguous: tuple | None = None
    # the downlink frames the G474 dropped since boot, by cause (fw_wire.c fw_deframer: bad COBS, bad CRC, overrun, other): the tail after the ambiguity's (#519); None: a layout before it
    down: tuple | None = None
    # the host silences (#945): (begun, quiet now 0/1, the longest one the host came back from in ms): the tail after the downlink's; None: a layout before it
    quiet: tuple | None = None
    # the TARGETs the G474 did not take as sent (#1158): (late or replayed dropped, refused — no crank angle, outside the envelope, over the
    # acceleration limit, each a fault — slewed cut to FW_SLEW): the tail after the silences'; None: a layout before it. With tgt (STATUS) the
    # host splits "the firmware dropped old frames" from "the USB went deaf" (bad_crc/down say the second).
    tgt: tuple | None = None


@dataclass(frozen=True)
class DiagRead:
    """One register of a FollowDiag: when it was asked and answered (G474 s; `asked` NaN: never sent; only `answered` NaN: no answer by the
    diagnosis' end), and the bytes the drive sent between the reply's code and its CRC."""

    code: int
    asked: float
    answered: float
    data: bytes = b""


@dataclass(frozen=True)
class FollowDiag:
    """What the G474 read of a leg's drive when it stopped following F5 (FDIAG, firmware/g474/core/fw_boot.c, #1866). `n` counts them since the
    board's boot; `t` and `done` are the fault's and the diagnosis' end, G474 s. A code of `end` or `hold` past the host's names is a newer board's."""

    n: int
    leg: int
    end: int  # DIAG_ENDS
    hold: int  # DIAG_HOLDS: what the end ordered for the leg (its F5 may reach the bus later: docs/hardware/controller-g474.md §10)
    t: float
    done: float
    command: float  # crank deg, as it stood at the fault before any hold
    read: float  # crank deg: the leg's last position read then
    origin: float  # crank deg: 0x35, in the whole turn the leg's angle is in; NaN: not answered
    reads: tuple[DiagRead, ...]  # in the order the board asks


@dataclass(frozen=True)
class Reply:
    seq: int
    ok: bool
    text: str = ""


def config_wiring(n: int) -> struct.Struct:
    """CONFIG's wiring for `n` drives: addr, sign, turns, current (the frame's body after seq, and the CRC's input)."""
    return struct.Struct(f"<{n}B{n}b{n}h{n}H")


def config_crc(addr, sign, turns, current=(CURRENT_DEFAULT,) * N) -> int:
    return zlib.crc32(config_wiring(len(addr)).pack(*addr, *sign, *turns, *current)) & 0xFFFFFFFF


def aux_lost(prev: int | None, seq: int) -> int:
    """AUXLINEs the G474's USB could not take between its count `prev` and `seq` (16-bit, wrapping): a seq going back is a G474 that
    restarted, nothing lost; no `prev` (the first line), nothing lost."""
    lost = 0 if prev is None else (seq - prev - 1) & 0xFFFF
    return lost if lost < 0x8000 else 0


class LinkError(RuntimeError):
    """The machine cannot be reached or did not answer (not a refusal: that is a ValueError, as the simulator's)."""


class PortOpenError(LinkError):
    """The device could not be opened (linksup's `_connect` wrapping a PortUnavailable, its `busy` and `gone` kept): the attempt cost nothing, so
    whoever paces the next one (host/served/relink.py) does not treat it as an open that spent a link."""

    def __init__(self, message: str, busy: bool = False, gone: bool = False):
        super().__init__(message)
        self.busy, self.gone = busy, gone


class Unanswered(LinkError):
    """A command the G474 did not answer while its STATUS still flowed (RtMachine.power: the link is then declared lost, the G474 not
    hearing us). Kept apart from a link that dropped under the command: with every leg silent it is the drives' state (a reboot waits on a
    drive with no motor power: host/served/realsession.py reprobe), not the board's silence."""


class LinkBusy(LinkError):
    """A write could not take the pipe within the lock wait: the frame was not sent. Contention, not a dead pipe, so it is never a loss by itself
    (a holder that overran its write budget fails its own write, which declares the loss)."""


class LinkClosed(OSError):
    """The pipe is gone (unplugged, closed, or a write that cannot go)."""


# The link's timing and buffer constants that code outside the link reads.
REPLY_TIMEOUT = 0.5  # s a POWER or CONFIG waits for its REPLY. Measured POWER-to-REPLY (214 samples): p50 0.37, p90 0.77, p99 1.22, max 1.36 ms.
# 0.5 s has no derivation (0.1 s was proposed, not applied).
AUX_KEEP = 16384  # ESP32-C3 lines kept (AUXLINE: host/machine/espaux.py reads them): an answer's WAIT_MAX (5 s) of lines at the
# link's most (~2200/s: 45-byte lines at 1 Mbaud) fits, so a stream listened to for `wait` is whole
IDLE_STATES = (
    "off",
    "booting",
)  # a loss here needs no stop: the drives are disabled, unless `booting` reports a drive on (`running`)
