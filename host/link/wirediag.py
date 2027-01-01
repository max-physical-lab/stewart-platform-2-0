"""A follow fault's diagnosis on the wire (host/link/wire.py FDIAG, #1866): its codec. The G474's end is firmware/g474/core/fw_wire.c fw_wire_fdiag; what the
fields mean is host/base/linkvocab.py FollowDiag, and the row the log keeps is host/link/linkwatch.py's."""

from __future__ import annotations

import struct

from .wireframe import WireError, frame, from_us, to_us
from host.base.fwcfg import STEWART, MachineDef
from host.base.linkvocab import T_FDIAG, DiagRead, FollowDiag

_HEAD = struct.Struct("<HBBBqq3fB")  # n, leg, end, hold, t, done, command, read, origin, count
_READ = struct.Struct("<BqqB6s")  # code, asked, answered, len, data
_DATA = 6


def encode(msg: FollowDiag, m: MachineDef = STEWART) -> bytes:
    if not 0 <= msg.leg < m.n or any(len(r.data) > _DATA for r in msg.reads):
        raise WireError(f"follow diagnosis {msg!r}: a leg 0-{m.n - 1}, at most {_DATA} bytes a register")
    head = _HEAD.pack(
        msg.n,
        msg.leg,
        msg.end,
        msg.hold,
        to_us(msg.t),
        to_us(msg.done),
        msg.command,
        msg.read,
        msg.origin,
        len(msg.reads),
    )
    return frame(
        T_FDIAG,
        head + b"".join(_READ.pack(r.code, to_us(r.asked), to_us(r.answered), len(r.data), r.data) for r in msg.reads),
    )


def decode(p: bytes, m: MachineDef = STEWART) -> FollowDiag:
    n, leg, end, hold, t, done, command, read, origin, count = _HEAD.unpack(p[: _HEAD.size])
    body = p[_HEAD.size :]
    if leg >= m.n or len(body) != count * _READ.size:
        raise WireError(f"follow diagnosis: leg {leg}, {len(body)} bytes for {count} registers")
    reads = []
    for code, asked, answered, k, data in _READ.iter_unpack(body):
        if k > _DATA:
            raise WireError(f"follow diagnosis: 0x{code:02x} says {k} bytes")
        reads.append(DiagRead(code, from_us(asked), from_us(answered), data[:k]))
    return FollowDiag(n, leg, end, hold, from_us(t), from_us(done), command, read, origin, tuple(reads))
