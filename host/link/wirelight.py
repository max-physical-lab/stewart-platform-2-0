"""The lamp's frames (host/link/wire.py LIGHT, LIGHTST): a duty per mille down, the board's duty up."""

from __future__ import annotations

import struct

from .wireframe import WireError, frame
from host.base.linkvocab import LIGHT_LEVEL_MAX, LIGHT_QUERY, T_LIGHT, T_LIGHTST, LightCmd, LightState

_F = struct.Struct("<HH")  # seq, level


def encode(msg: LightCmd | LightState) -> bytes:
    if not (0 <= msg.level <= LIGHT_LEVEL_MAX or (isinstance(msg, LightCmd) and msg.level == LIGHT_QUERY)):
        raise WireError(f"light level {msg.level!r}: 0-{LIGHT_LEVEL_MAX}")
    return frame(T_LIGHT if isinstance(msg, LightCmd) else T_LIGHTST, _F.pack(msg.seq, msg.level))


def decode_cmd(p: bytes) -> LightCmd:
    seq, level = _F.unpack(p)
    if level > LIGHT_LEVEL_MAX and level != LIGHT_QUERY:
        raise WireError(f"light level {level}")
    return LightCmd(seq, level)


def decode_state(p: bytes) -> LightState:
    seq, level = _F.unpack(p)
    if level > LIGHT_LEVEL_MAX:
        raise WireError(f"light level {level}")
    return LightState(level, seq)
