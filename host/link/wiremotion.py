"""The MOTION frame (host/link/wire.py): the host's explicit request for a new motion, naming the host-silence hold it ends (SC3, #1199)."""

from __future__ import annotations

import struct

from .wireframe import frame
from host.base.linkvocab import T_MOTION, MotionCmd

_F = struct.Struct("<HI")  # seq, epoch (HEALTH quiet's count)


def encode(msg: MotionCmd) -> bytes:
    return frame(T_MOTION, _F.pack(msg.seq, msg.epoch))


def decode_cmd(p: bytes) -> MotionCmd:
    seq, epoch = _F.unpack(p)
    return MotionCmd(seq, epoch)
