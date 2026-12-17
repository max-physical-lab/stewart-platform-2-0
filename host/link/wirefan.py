"""The cooling fan's frames (host/link/wire.py FAN, FANST, and HEALTH's fan tail): their codec, apart from wire.py so each stays under the file-length rule."""

from __future__ import annotations

import struct

from .wireframe import WireError, frame
from host.base.linkvocab import FAN_LEVEL_MAX, FAN_QUERY, T_FAN, T_FANST, FanCmd, FanState

_CMD = struct.Struct("<HH")  # FAN: seq, level
_SEQ = struct.Struct("<H")
TAIL = struct.Struct("<HHHB")  # HEALTH's fan tail (level, pm, duty, kick); FANST is its seq, then the same


def tail(f: FanState) -> bytes:
    if not (0 <= f.level <= FAN_LEVEL_MAX and 0 <= f.pm <= 1000 and 0 <= f.duty <= 1000):
        raise WireError(f"fan state {f!r}: a level is 0-{FAN_LEVEL_MAX}, a duty 0-1000")
    return TAIL.pack(f.level, f.pm, f.duty, 1 if f.kick else 0)


def encode_cmd(msg: FanCmd) -> bytes:
    if not (0 <= msg.level <= FAN_LEVEL_MAX or msg.level == FAN_QUERY):
        raise WireError(f"fan level {msg.level!r}: 0-{FAN_LEVEL_MAX}, or {FAN_QUERY} to only ask")
    return frame(T_FAN, _CMD.pack(msg.seq, msg.level))


def encode(msg: FanCmd | FanState) -> bytes:
    if isinstance(msg, FanCmd):
        return encode_cmd(msg)
    return frame(T_FANST, _SEQ.pack(msg.seq) + tail(msg))


def decode_tail(b: bytes, seq: int = 0) -> FanState:
    level, pm, duty, kick = TAIL.unpack(b)
    if level > FAN_LEVEL_MAX or pm > 1000 or duty > 1000 or kick > 1:
        raise WireError("fan state out of range")
    return FanState(level, pm, duty, bool(kick), seq)


def decode_cmd(p: bytes) -> FanCmd:
    seq, level = _CMD.unpack(p)
    if level > FAN_LEVEL_MAX and level != FAN_QUERY:
        raise WireError(f"fan level {level}")
    return FanCmd(seq, level)


def decode_state(p: bytes) -> FanState:
    (seq,) = _SEQ.unpack(p[: _SEQ.size])
    return decode_tail(p[_SEQ.size :], seq)
