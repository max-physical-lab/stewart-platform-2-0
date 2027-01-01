"""The HEALTH frame (firmware/g474/core/fw_wire.c fw_wire_health): the fixed part, then each tail a newer firmware added, in order: reset and
uptime, the turns, the ESP link, the fan, the motor supply (wirempwr), the ambiguity (here), the downlink drops and the host silences (here). Every tail is
additive: an older board's frame stops after the last tail it has, and the decode reads None for each tail it lacks. host/link/wire.py
frames it (T_HEALTH) and dispatches here."""

from __future__ import annotations

import functools
import math
import struct
from typing import NamedTuple

from . import wirefan, wirempwr
from .wireframe import WireError
from host.base.fwcfg import CORE, STEWART, MachineDef, const
from host.base.linkvocab import RESETS, HealthMsg

# The G474 sends a HEALTH frame every FW_HEALTH_TICKS STATUS ticks (fw_app.h), each FW_TICK long (fw_cfg.h): 10 Hz on its own clock, which is link
# time (host/base/clock.py). A HEALTH older than HEALTH_STALE_FRAMES of those periods is no answer: the G474 has stopped reporting, so its silence
# and its ambiguous legs are not measured. HEALTH_STALE_FRAMES is named, not measured.
# HEALTH_STALE_S is in seconds of the host clock (host/base/clock.py), the clock a HEALTH's receipt is mapped onto (host/rtclient/health.py
# `take`, with the link offset). On REAL that is the wall (Clock(1.0)); on SIM it is the emulator's world, so a SIM bound is
# HEALTH_STALE_S / scale wall seconds. A held link stands still, so a HEALTH's age does not grow while it is held. The bound measures how long
# the G474 has been silent, not how old the state it reports is.
HEALTH_PERIOD_S = const("HEALTH_TICKS", CORE / "fw_app.h") * const("TICK")
HEALTH_STALE_FRAMES = 3
HEALTH_STALE_S = HEALTH_STALE_FRAMES * HEALTH_PERIOD_S

_HEALTH_RESET = struct.Struct("<BI")  # HEALTH tail: reset, up_ms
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


class _Layout(NamedTuple):
    """The parts whose size is the machine's."""

    head: (
        struct.Struct
    )  # seq, the core's five counts, asks/misses/skips/slips/giveups (a drive each), tec and rec (a bus each)
    turns: struct.Struct  # HEALTH tail: turns, turns_crc
    amb: struct.Struct  # HEALTH tail: the ambiguity's mask, then each drive's Δ


@functools.cache
def _layout(m: MachineDef) -> _Layout:
    return _Layout(
        struct.Struct(f"<H5I{5 * m.n}I{2 * m.buses}B"), struct.Struct(f"<{m.n}hI"), struct.Struct(f"<B{m.n}h")
    )


# the ambiguity tail: mask u8 (bit i = leg i's last origin was refused as ambiguous and no origin has taken since), then each leg's Δ in tenths of a
# degree (0 where the bit is clear). It is how the host names the legs (host/served/realturn.py named_legs): the fault text holds 192 bytes and cannot
# name three legs. It rides on HEALTH, not STATUS: STATUS is read to the exact length, so a longer one would drop every frame of an older host.
AMB_TAIL = _layout(STEWART).amb


def amb_tail(delta: tuple[float | None, ...], m: MachineDef = STEWART) -> bytes:
    if len(delta) != m.n or any(d is not None and not math.isfinite(d) for d in delta):
        raise WireError(f"ambiguous: {m.n} entries, each None or a finite Δ (rad)")
    mask = sum(1 << i for i, d in enumerate(delta) if d is not None)
    tenths = [0 if d is None else round(math.degrees(d) * 10) for d in delta]
    if any(not -32768 <= t <= 32767 for t in tenths):
        raise WireError("ambiguous: a Δ out of range")
    return _layout(m).amb.pack(mask, *tenths)


def decode_amb_tail(b: bytes, m: MachineDef = STEWART) -> tuple[float | None, ...]:
    mask, *tenths = _layout(m).amb.unpack(b)
    return tuple(math.radians(t / 10) if mask >> i & 1 else None for i, t in enumerate(tenths))


def _tails(m: MachineDef) -> tuple[tuple[str, int], ...]:
    """The tails `m`'s firmware sends, in order, each with its size; an older image's frame stops after its last."""
    at = _layout(m)
    return (
        ("reset", _HEALTH_RESET.size),
        ("turns", at.turns.size),
        *((("aux", _HEALTH_AUX.size),) if m.esp else ()),
        *((("fan", wirefan.TAIL.size),) if m.fan else ()),
        ("mpwr", wirempwr.TAIL.size),
        ("amb", at.amb.size),
        ("down", _HEALTH_DOWN.size),
        ("quiet", _HEALTH_QUIET.size),
        ("tgt", _HEALTH_TGT.size),
    )


def _pack_tail(name: str, msg: HealthMsg, m: MachineDef) -> bytes | None:
    """The tail `name` of `msg` (None: it has none, and no later tail goes without it)."""
    if name == "reset":
        return None if msg.reset is None or msg.up_ms is None else _HEALTH_RESET.pack(msg.reset, msg.up_ms)
    if name == "turns":
        if msg.turns is None or msg.turns_crc is None:
            return None
        return _layout(m).turns.pack(*msg.turns, msg.turns_crc)
    if name == "aux":
        return None if msg.aux is None else _HEALTH_AUX.pack(*msg.aux)
    if name == "fan":
        return None if msg.fan is None else wirefan.tail(msg.fan)
    if name == "mpwr":
        return None if msg.mpwr is None else wirempwr.tail(msg.mpwr)
    if name == "amb":
        return None if msg.ambiguous is None else amb_tail(msg.ambiguous, m)
    if name == "down":
        return None if msg.down is None else _HEALTH_DOWN.pack(*msg.down)
    if name == "quiet":
        return None if msg.quiet is None else _HEALTH_QUIET.pack(*msg.quiet)
    return None if msg.tgt is None else _HEALTH_TGT.pack(*msg.tgt)


def encode_body(msg: HealthMsg, m: MachineDef = STEWART) -> bytes:
    body = _layout(m).head.pack(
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
    for name, _ in _tails(m):
        if (tail := _pack_tail(name, msg, m)) is None:
            break
        body += tail
    return body


def decode_body(p: bytes, m: MachineDef = STEWART) -> HealthMsg:
    head = _layout(m).head
    parts: dict[str, bytes] = {}
    end = head.size
    for name, size in _tails(m):
        if len(p) <= end:
            break
        parts[name], end = p[end : end + size], end + size
    if len(p) != end:
        raise WireError("health: wrong length")
    v = head.unpack(p[: head.size])
    n, b = m.n, 6 + 5 * m.n
    reset, up_ms = _HEALTH_RESET.unpack(parts["reset"]) if "reset" in parts else (None, None)
    turns = _layout(m).turns.unpack(parts["turns"]) if "turns" in parts else None
    if reset is not None and reset >= len(RESETS):
        raise WireError("health: reset cause out of range")
    return HealthMsg(
        v[0],
        v[1],
        v[2],
        v[3],
        v[4],
        v[5],
        v[b : b + m.buses],
        v[b + m.buses : b + 2 * m.buses],
        *(v[6 + k * n : 6 + (k + 1) * n] for k in range(5)),
        reset,
        up_ms,
        None if turns is None else turns[:n],
        None if turns is None else turns[n],
        _HEALTH_AUX.unpack(parts["aux"]) if "aux" in parts else None,
        wirefan.decode_tail(parts["fan"]) if "fan" in parts else None,
        wirempwr.decode_tail(parts["mpwr"]) if "mpwr" in parts else None,
        decode_amb_tail(parts["amb"], m) if "amb" in parts else None,
        _HEALTH_DOWN.unpack(parts["down"]) if "down" in parts else None,
        _HEALTH_QUIET.unpack(parts["quiet"]) if "quiet" in parts else None,
        _HEALTH_TGT.unpack(parts["tgt"]) if "tgt" in parts else None,
    )
