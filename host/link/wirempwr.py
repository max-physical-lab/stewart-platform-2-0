"""The motor supply's switch frames (host/link/wire.py MPWR and MPWRST, and HEALTH's motor tail): their codec, apart from wire.py so each stays under the
file-length rule. The firmware side is firmware/g474/core/fw_mpwr.c (the rules) and fw_wire.c (the frames); the encoder here is the one the goldens test."""

from __future__ import annotations

import struct

from .wireframe import WireError, frame
from host.base.linkvocab import MPWR_OFF, MPWR_ON, MPWR_QUERY, T_MPWR, T_MPWRST, MpwrCmd, MpwrState

_CMD = struct.Struct("<HB")  # MPWR: seq, level
_SEQ = struct.Struct("<H")
TAIL = struct.Struct("<BIH")  # HEALTH's motor tail (on, ms, dwell_ms); MPWRST is its seq, then the same


def tail(s: MpwrState) -> bytes:
    if not (0 <= s.ms <= 0xFFFFFFFF and 0 <= s.dwell_ms <= 0xFFFF):
        raise WireError(f"motor supply state {s!r}: ms is a u32, dwell_ms a u16")
    return TAIL.pack(1 if s.on else 0, s.ms, s.dwell_ms)


def encode_cmd(msg: MpwrCmd) -> bytes:
    if msg.level not in (MPWR_OFF, MPWR_ON, MPWR_QUERY):
        raise WireError(f"motor power level {msg.level!r}: 0 (off), 1 (on), or {MPWR_QUERY} to only ask")
    return frame(T_MPWR, _CMD.pack(msg.seq, msg.level))


def encode(msg: MpwrCmd | MpwrState) -> bytes:
    if isinstance(msg, MpwrCmd):
        return encode_cmd(msg)
    return frame(T_MPWRST, _SEQ.pack(msg.seq) + tail(msg))


def decode_tail(b: bytes, seq: int = 0) -> MpwrState:
    on, ms, dwell = TAIL.unpack(b)
    if on > 1:
        raise WireError("motor supply state out of range")
    return MpwrState(bool(on), ms, dwell, seq)


def decode_cmd(p: bytes) -> MpwrCmd:
    seq, level = _CMD.unpack(p)
    if level not in (MPWR_OFF, MPWR_ON, MPWR_QUERY):
        raise WireError(f"motor power level {level}")
    return MpwrCmd(seq, level)


def decode_state(p: bytes) -> MpwrState:
    (seq,) = _SEQ.unpack(p[: _SEQ.size])
    return decode_tail(p[_SEQ.size :], seq)
