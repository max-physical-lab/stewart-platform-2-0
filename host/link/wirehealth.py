"""The HEALTH frame (firmware/g474/core/fw_wire.c fw_wire_health): the fixed part, then each tail a newer firmware added, in order: reset and
uptime, the turns, the ESP link, the fan, the motor supply (wirempwr), the ambiguity (here), the downlink drops and the host silences (here). Every tail is
additive: an older board's frame stops after the last tail it has, and the decode reads None for each tail it lacks. host/link/wire.py
frames it (T_HEALTH) and dispatches here."""

from __future__ import annotations

import functools
import math
import struct
from collections.abc import Callable
from typing import Any, NamedTuple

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


class _Tail(NamedTuple):
    size: int
    pack: Callable[[HealthMsg], bytes | None]  # None: the message has none, and no later tail goes without it
    unpack: Callable[[bytes], dict[str, Any]]  # the HealthMsg fields it carries


def _one(field: str, size: int, pack: Callable[[Any], bytes], unpack: Callable[[bytes], Any]) -> _Tail:
    """A tail that is one field."""
    return _Tail(
        size, lambda msg: None if (v := getattr(msg, field)) is None else pack(v), lambda b: {field: unpack(b)}
    )


def _struct(field: str, layout: struct.Struct) -> _Tail:
    return _one(field, layout.size, lambda v: layout.pack(*v), layout.unpack)


def _reset(b: bytes) -> dict[str, Any]:
    reset, up_ms = _HEALTH_RESET.unpack(b)
    if reset >= len(RESETS):
        raise WireError("health: reset cause out of range")
    return {"reset": reset, "up_ms": up_ms}


@functools.cache
def _tails(m: MachineDef) -> tuple[_Tail, ...]:
    """The tails `m`'s firmware sends, in order; an older image's frame stops after its last."""
    turns, amb = _layout(m).turns, _layout(m).amb
    return (
        _Tail(
            _HEALTH_RESET.size,
            lambda msg: None if msg.reset is None or msg.up_ms is None else _HEALTH_RESET.pack(msg.reset, msg.up_ms),
            _reset,
        ),
        _Tail(
            turns.size,
            lambda msg: None if msg.turns is None or msg.turns_crc is None else turns.pack(*msg.turns, msg.turns_crc),
            lambda b: {"turns": turns.unpack(b)[: m.n], "turns_crc": turns.unpack(b)[m.n]},
        ),
        *((_struct("aux", _HEALTH_AUX),) if m.esp else ()),
        *((_one("fan", wirefan.TAIL.size, wirefan.tail, wirefan.decode_tail),) if m.fan else ()),
        _one("mpwr", wirempwr.TAIL.size, wirempwr.tail, wirempwr.decode_tail),
        _one("ambiguous", amb.size, lambda v: amb_tail(v, m), lambda b: decode_amb_tail(b, m)),
        _struct("down", _HEALTH_DOWN),
        _struct("quiet", _HEALTH_QUIET),
        _struct("tgt", _HEALTH_TGT),
    )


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
    for tail in _tails(m):
        if (packed := tail.pack(msg)) is None:
            break
        body += packed
    return body


def decode_body(p: bytes, m: MachineDef = STEWART) -> HealthMsg:
    head = _layout(m).head
    cut: list[tuple[_Tail, bytes]] = []
    end = head.size
    for tail in _tails(m):
        if len(p) <= end:
            break
        cut.append((tail, p[end : end + tail.size]))
        end += tail.size
    if len(p) != end:
        raise WireError("health: wrong length")
    v = head.unpack(p[: head.size])
    n, b = m.n, 6 + 5 * m.n
    fields: dict[str, Any] = {}
    for tail, part in cut:
        fields |= tail.unpack(part)
    seq, f5_deferred, f5_clipped, stray, bad_crc, tx_refused = v[:6]
    asks, misses, skips, slips, giveups = (v[6 + k * n : 6 + (k + 1) * n] for k in range(5))
    tec, rec = v[b : b + m.buses], v[b + m.buses : b + 2 * m.buses]
    return HealthMsg(
        seq,
        f5_deferred,
        f5_clipped,
        stray,
        bad_crc,
        tx_refused,
        tec,
        rec,
        asks,
        misses,
        skips,
        slips,
        giveups,
        **fields,
    )
