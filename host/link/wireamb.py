"""HEALTH's ambiguity tail (wire rev 3, after the motor supply's: host/link/wire.py): its codec, apart from wire.py so each stays under the file-length
rule. mask u8 (bit i = leg i's last origin was refused as ambiguous and no origin has taken since) and 6 x i16 Δ in tenths of a degree (0 where the
bit is clear). It is how the host names the legs (host/served/realturn.py named_legs): the fault text holds 192 bytes and cannot name three legs.
It rides on HEALTH, not STATUS: STATUS is read to the exact length, so a longer one would drop every frame of an older host.
The firmware side is firmware/g474/core/fw_wire.c; the encoder here is the one the goldens test."""

from __future__ import annotations

import math
import struct

from .wireframe import WireError
from host.base.linkvocab import N


TAIL = struct.Struct("<B6h")  # mask, then each leg's Δ in tenths of a degree


def tail(delta: tuple[float | None, ...]) -> bytes:
    if len(delta) != N or any(d is not None and not math.isfinite(d) for d in delta):
        raise WireError(f"ambiguous: {N} entries, each None or a finite Δ (rad)")
    mask = sum(1 << i for i, d in enumerate(delta) if d is not None)
    tenths = [0 if d is None else round(math.degrees(d) * 10) for d in delta]
    if any(not -32768 <= t <= 32767 for t in tenths):
        raise WireError("ambiguous: a Δ out of range")
    return TAIL.pack(mask, *tenths)


def decode_tail(b: bytes) -> tuple[float | None, ...]:
    mask, *tenths = TAIL.unpack(b)
    return tuple(math.radians(t / 10) if mask >> i & 1 else None for i, t in enumerate(tenths))
