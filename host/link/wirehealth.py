"""The HEALTH frame (firmware/g474/core/fw_wire.c fw_wire_health): the fixed part, then each tail a newer firmware added, in order: reset and
uptime, the turns, the ESP link, the fan, the motor supply (wirempwr), the ambiguity (here), the downlink drops and the host silences (here). Every tail is
additive: an older board's frame stops after the last tail it has, and the decode reads None for each tail it lacks. host/link/wire.py
frames it (T_HEALTH) and dispatches here."""

from __future__ import annotations

import math
import struct

from . import wirefan, wirempwr
from .wireframe import WireError
from host.base.fwcfg import CORE, const
from host.base.linkvocab import RESETS, HealthMsg, N

# The G474 sends a HEALTH frame every FW_HEALTH_TICKS STATUS ticks (fw_app.h), each FW_TICK long (fw_cfg.h): 10 Hz on its own clock, which is link
# time (host/base/clock.py). A HEALTH older than HEALTH_STALE_FRAMES of those periods is no answer: the G474 has stopped reporting, so its silence
# and its ambiguous legs are not measured. HEALTH_STALE_FRAMES is named, not measured.
# HEALTH_STALE_S is in seconds of the host clock (host/base/clock.py), the clock a HEALTH's receipt is mapped onto (host/rtclient/machine.py
# `_on_health`, with the link offset). On REAL that is the wall (Clock(1.0)); on SIM it is the emulator's world, so a SIM bound is
# HEALTH_STALE_S / scale wall seconds. A held link stands still, so a HEALTH's age does not grow while it is held. The bound measures how long
# the G474 has been silent, not how old the state it reports is.
HEALTH_PERIOD_S = const("HEALTH_TICKS", CORE / "fw_app.h") * const("TICK")
HEALTH_STALE_FRAMES = 3
HEALTH_STALE_S = HEALTH_STALE_FRAMES * HEALTH_PERIOD_S

_HEALTH = struct.Struct(
    "<H5I30I4B"
)  # seq, the core's five counts, asks/misses/skips/slips/giveups (6 each), tec (2), rec (2)
_HEALTH_RESET = struct.Struct("<BI")  # HEALTH tail: reset, up_ms
_HEALTH_TURNS = struct.Struct("<6hI")  # HEALTH tail: turns, turns_crc
_HEALTH_AUX = struct.Struct(
    "<7I"
)  # HEALTH tail: the ESP32-C3 link on USART3 (fw_aux.h): bytes, good, bad, uart_err, gaps, last_seq, age_ms
_HEALTH_DOWN = struct.Struct(
    "<4I"
)  # HEALTH tail: the downlink frames dropped by cause (fw_wire.c): bad COBS, bad CRC, overrun, other
_HEALTH_QUIET = struct.Struct(
    "<IBH"
)  # HEALTH tail: host silences begun, quiet now 0/1, the longest come back from (ms) (#945, #953)
_HEALTH_TGT = struct.Struct("<3I")  # HEALTH tail (last): TARGETs dropped late, refused, slewed cut (#1158)


# the ambiguity tail: mask u8 (bit i = leg i's last origin was refused as ambiguous and no origin has taken since), then each leg's Δ in tenths of a
# degree (0 where the bit is clear). It is how the host names the legs (host/served/realturn.py named_legs): the fault text holds 192 bytes and cannot
# name three legs. It rides on HEALTH, not STATUS: STATUS is read to the exact length, so a longer one would drop every frame of an older host.
AMB_TAIL = struct.Struct("<B6h")


def amb_tail(delta: tuple[float | None, ...]) -> bytes:
    if len(delta) != N or any(d is not None and not math.isfinite(d) for d in delta):
        raise WireError(f"ambiguous: {N} entries, each None or a finite Δ (rad)")
    mask = sum(1 << i for i, d in enumerate(delta) if d is not None)
    tenths = [0 if d is None else round(math.degrees(d) * 10) for d in delta]
    if any(not -32768 <= t <= 32767 for t in tenths):
        raise WireError("ambiguous: a Δ out of range")
    return AMB_TAIL.pack(mask, *tenths)


def decode_amb_tail(b: bytes) -> tuple[float | None, ...]:
    mask, *tenths = AMB_TAIL.unpack(b)
    return tuple(math.radians(t / 10) if mask >> i & 1 else None for i, t in enumerate(tenths))


def encode_body(msg: HealthMsg) -> bytes:
    body = _HEALTH.pack(
        msg.seq,
        msg.f5_deferred,
        msg.f5_clipped,
        msg.stray,
        msg.bad_crc,
        msg.tx_refused,
        *msg.asks,
        *msg.misses,
        *msg.skips,
        *msg.slips,
        *msg.giveups,
        *msg.tec,
        *msg.rec,
    )
    if msg.reset is not None and msg.up_ms is not None:
        body += _HEALTH_RESET.pack(msg.reset, msg.up_ms)
        if msg.turns is not None and msg.turns_crc is not None:
            body += _HEALTH_TURNS.pack(*msg.turns, msg.turns_crc)
            if msg.aux is not None:
                body += _HEALTH_AUX.pack(*msg.aux)
                if msg.fan is not None:
                    body += wirefan.tail(msg.fan)
                    if (
                        msg.mpwr is not None
                    ):  # (the motor tail follows the fan's; a motor state without a fan tail is no layout)
                        body += wirempwr.tail(msg.mpwr)
                        if (
                            msg.ambiguous is not None
                        ):  # (the ambiguity tail follows the motor's: no layout without the one before it)
                            body += amb_tail(msg.ambiguous)
                            if (
                                msg.down is not None
                            ):  # (the downlink tail follows the ambiguity's: no layout without the one before it)
                                body += _HEALTH_DOWN.pack(*msg.down)
                                if msg.quiet is not None:  # (the host-silence tail follows the downlink's)
                                    body += _HEALTH_QUIET.pack(*msg.quiet)
                                    if msg.tgt is not None:  # (the TARGET-drops tail follows the silences')
                                        body += _HEALTH_TGT.pack(*msg.tgt)
    return body


def decode_body(p: bytes) -> HealthMsg:
    base = _HEALTH.size
    tail_reset = base + _HEALTH_RESET.size
    tail_turns = tail_reset + _HEALTH_TURNS.size
    tail_aux = tail_turns + _HEALTH_AUX.size
    tail_fan = tail_aux + wirefan.TAIL.size
    tail_mpwr = tail_fan + wirempwr.TAIL.size
    tail_amb = tail_mpwr + AMB_TAIL.size
    tail_down = tail_amb + _HEALTH_DOWN.size
    tail_quiet = tail_down + _HEALTH_QUIET.size
    tail_tgt = tail_quiet + _HEALTH_TGT.size
    # (older layouts: base, then + each tail in order; each reads None for what it lacks)
    if len(p) not in (
        base,
        tail_reset,
        tail_turns,
        tail_aux,
        tail_fan,
        tail_mpwr,
        tail_amb,
        tail_down,
        tail_quiet,
        tail_tgt,
    ):
        raise WireError("health: wrong length")
    v = _HEALTH.unpack(p[:base])  # seq, the core's five, asks/misses/skips/slips/giveups (six each), tec (2), rec (2)
    reset, up_ms = _HEALTH_RESET.unpack(p[base:tail_reset]) if len(p) > base else (None, None)
    tail = _HEALTH_TURNS.unpack(p[tail_reset:tail_turns]) if len(p) > tail_reset else None
    aux = _HEALTH_AUX.unpack(p[tail_turns:tail_aux]) if len(p) > tail_turns else None
    fan = wirefan.decode_tail(p[tail_aux:tail_fan]) if len(p) > tail_aux else None
    mpwr = wirempwr.decode_tail(p[tail_fan:tail_mpwr]) if len(p) >= tail_mpwr else None
    ambiguous = decode_amb_tail(p[tail_mpwr:tail_amb]) if len(p) >= tail_amb else None
    down = _HEALTH_DOWN.unpack(p[tail_amb:tail_down]) if len(p) >= tail_down else None
    quiet = _HEALTH_QUIET.unpack(p[tail_down:tail_quiet]) if len(p) >= tail_quiet else None
    tgt = _HEALTH_TGT.unpack(p[tail_quiet:tail_tgt]) if len(p) == tail_tgt else None
    if reset is not None and reset >= len(RESETS):
        raise WireError("health: reset cause out of range")
    return HealthMsg(
        v[0],
        v[1],
        v[2],
        v[3],
        v[4],
        v[5],
        v[36:38],
        v[38:40],
        v[6:12],
        v[12:18],
        v[18:24],
        v[24:30],
        v[30:36],
        reset,
        up_ms,
        None if tail is None else tail[:6],
        None if tail is None else tail[6],
        aux,
        fan,
        mpwr,
        ambiguous,
        down,
        quiet,
        tgt,
    )
