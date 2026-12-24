"""The wire's framing (host/link/wire.py has the format): CRC-16/CCITT-FALSE, COBS, and a frame = COBS(type, payload, crc16) + 0x00."""

from __future__ import annotations

import math
import struct
from binascii import crc_hqx

from cobs import (
    cobs as _cobs,
)  # the C codec (pinned in pyproject.toml, #494): 0.12-0.22 us a frame; the pure-Python walk took 2.5-6 us

from host.base.linkvocab import NONE_US

MAX_FRAME = 512  # bytes of a frame before COBS


class WireError(ValueError):
    """A frame that cannot be made (a field out of range) or read (a body that does not parse)."""


def to_us(t: float) -> int:
    return NONE_US if not math.isfinite(t) else round(t * 1e6)


def from_us(us: int) -> float:
    return math.nan if us == NONE_US else us * 1e-6


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF); binascii's CRC-CCITT is exactly it, in C (0x29B1 on b"123456789")."""
    return crc_hqx(data, 0xFFFF)


def cobs_encode(data: bytes) -> bytes:
    """Canonical COBS: a full run of 254 non-zero bytes is 0xFF + the run, with no 0x01 after it (data that ends on a full run has no
    short block after it, as a C encoder writes it)."""
    return _cobs.encode(data)


def cobs_decode(data: bytes) -> bytes:
    """The body of one COBS frame -> its bytes. WireError on a block past the end (or a 0x00 code). The C codec refuses those and also a
    0x00 inside a block; that one is read as data, as it always was, by the walk below (which is the old pure-Python codec)."""
    try:
        return _cobs.decode(data)
    except _cobs.DecodeError:
        return _cobs_walk(data)


def _cobs_walk(data: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        code = data[i]
        if code == 0 or i + code > n:
            raise WireError("bad COBS block")
        out += data[i + 1 : i + code]
        i += code
        if code != 0xFF and i < n:
            out.append(0)
    return bytes(out)


def frame(kind: int, payload: bytes) -> bytes:
    body = bytes([kind]) + payload
    return cobs_encode(body + struct.pack("<H", crc16(body))) + b"\x00"
