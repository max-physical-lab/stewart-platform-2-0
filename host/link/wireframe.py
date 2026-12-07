"""The wire's framing (host/link/wire.py has the format): CRC-16/CCITT-FALSE, COBS, and a frame = COBS(type, payload, crc16) + 0x00."""

from __future__ import annotations

import struct
from binascii import crc_hqx

MAX_FRAME = 512  # bytes of a frame before COBS


class WireError(ValueError):
    """A frame that cannot be made (a field out of range) or read (a body that does not parse)."""


def crc16(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF); binascii's CRC-CCITT is exactly it, in C (0x29B1 on b"123456789")."""
    return crc_hqx(data, 0xFFFF)


def cobs_encode(data: bytes) -> bytes:
    out, block, start, full = bytearray(), bytearray(), 1, False
    for b in data:
        full = False
        if b == 0:
            out.append(start)
            out += block
            block.clear()
            start = 1
        else:
            block.append(b)
            start += 1
            if start == 0xFF:  # a full run of 254 non-zero bytes
                out.append(start)
                out += block
                block.clear()
                start, full = 1, True
    if not full:  # (data that ends on a full run has no short block after it: the canonical COBS, as a C encoder writes it)
        out.append(start)
        out += block
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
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
