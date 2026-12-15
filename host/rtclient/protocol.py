"""`sp2.rt/1` IPC binary + JSON wire codec matching `rtcore/crates/sp2-daemon/src/protocol.rs`."""

from __future__ import annotations

import json
import socket
import struct
from dataclasses import dataclass
from typing import Any

MAX_IPC_FRAME = 8 * 1024 * 1024
KIND_JSON_CMD, KIND_BIN_POSE, KIND_BIN_CRANK = 0x01, 0x02, 0x03
KIND_BIN_TELEMETRY, KIND_BIN_TAPE, KIND_JSON_EVENT = 0x81, 0x82, 0x83

_HEADER = struct.Struct("<IB")
_FAST_TARGET = struct.Struct("<7d")
_TELEM = struct.Struct("<d5B3x18dd3f3Q")
_TAPE_SAMPLE = struct.Struct("<d6f6fHBB")
TELEMETRY_BYTES, TAPE_SAMPLE_BYTES = _TELEM.size, _TAPE_SAMPLE.size

MACHINE_STATES = ("disconnected", "handshaking", "waiting_power", "off", "enabling", "on", "stopped", "fault")
BOARD_STATES: dict[int, str] = {0: "booting", 1: "off", 2: "enabling", 3: "on", 4: "stopped", 5: "fault"}
MODE_KINDS = ("Hold", "Trajectory", "PoseStream", "CrankStream")
FLAG_LINK_UP, FLAG_UNREACHABLE, FLAG_LOST_POSE, FLAG_STREAM_EXPIRED, FLAG_TRIM_FROZEN, FLAG_TRIPPED = (1 << i for i in range(6))


@dataclass(frozen=True)
class Telemetry:
    """50 Hz binary snapshot streamed from `sp2-daemon`."""

    t_s: float
    state: str
    board_state: str | None
    mode_kind: str
    qok: int
    flags: int
    pose: tuple[float, ...]
    q_cmd: tuple[float, ...]
    q_read: tuple[float, ...]
    theta_s: float
    jitter_p50_ms: float
    jitter_p99_ms: float
    jitter_max_ms: float
    ticks: int
    overruns: int
    trips: int

    @property
    def link_up(self) -> bool:
        return bool(self.flags & FLAG_LINK_UP)

    @property
    def lost_pose(self) -> bool:
        return bool(self.flags & FLAG_LOST_POSE)

    @property
    def tripped(self) -> bool:
        return bool(self.flags & FLAG_TRIPPED)


@dataclass(frozen=True)
class TapeSample:
    t_s: float
    q_cmd: tuple[float, ...]
    q_read: tuple[float, ...]
    status_seq: int
    board_state: int
    qok: int


def pack_frame(kind: int, payload: bytes) -> bytes:
    if (total := 1 + len(payload)) > MAX_IPC_FRAME:
        raise ValueError(f"IPC frame exceeds MAX_IPC_FRAME ({total} > {MAX_IPC_FRAME})")
    return _HEADER.pack(total, kind) + payload


def pack_json_cmd(cmd: dict[str, Any]) -> bytes:
    return pack_frame(KIND_JSON_CMD, json.dumps(cmd, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def pack_fast_target(kind: int, values: tuple[float, ...] | list[float], ttl_s: float) -> bytes:
    if len(values) != 6:
        raise ValueError(f"expected 6 values, got {len(values)}")
    return pack_frame(kind, _FAST_TARGET.pack(*values, float(ttl_s)))


def decode_telemetry(payload: bytes) -> Telemetry:
    if len(payload) != TELEMETRY_BYTES:
        raise ValueError(f"telemetry payload length {len(payload)} != {TELEMETRY_BYTES}")
    v = _TELEM.unpack(payload)
    sc, bc, mc = int(v[1]), int(v[2]), int(v[3])
    pose, q_cmd, q_read = (tuple(float(x) for x in v[a : a + 6]) for a in (6, 12, 18))
    st = MACHINE_STATES[sc] if sc < len(MACHINE_STATES) else "fault"
    mk = MODE_KINDS[mc] if mc < len(MODE_KINDS) else "Hold"
    return Telemetry(
        float(v[0]),
        st,
        BOARD_STATES.get(bc),
        mk,
        int(v[4]),
        int(v[5]),
        pose,
        q_cmd,
        q_read,
        float(v[24]),
        float(v[25]),
        float(v[26]),
        float(v[27]),
        int(v[28]),
        int(v[29]),
        int(v[30]),
    )


def decode_tape_batch(payload: bytes) -> list[TapeSample]:
    if len(payload) % TAPE_SAMPLE_BYTES != 0:
        raise ValueError(f"tape batch length {len(payload)} not multiple of {TAPE_SAMPLE_BYTES}")
    rows = (_TAPE_SAMPLE.unpack_from(payload, off) for off in range(0, len(payload), TAPE_SAMPLE_BYTES))
    return [TapeSample(float(v[0]), tuple(float(x) for x in v[1:7]), tuple(float(x) for x in v[7:13]), int(v[13]), int(v[14]), int(v[15])) for v in rows]


def recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf = bytearray(n)
    view, got = memoryview(buf), 0
    while got < n:
        chunk = sock.recv_into(view[got:])
        if chunk == 0:
            if got == 0:
                return None
            raise EOFError(f"truncated IPC frame ({got}/{n} bytes)")
        got += chunk
    return bytes(buf)


def read_frame(sock: socket.socket) -> tuple[int, bytes] | None:
    hdr = recv_exact(sock, 4)
    if hdr is None:
        return None
    (total,) = struct.unpack("<I", hdr)
    if total < 1 or total > MAX_IPC_FRAME:
        raise ValueError(f"invalid IPC frame length {total}")
    body = recv_exact(sock, total)
    if body is None:
        raise EOFError("EOF inside IPC frame body")
    return body[0], body[1:]
