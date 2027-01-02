"""`sp2.rt/19` IPC binary + JSON wire codec matching `rtcore/crates/sp2-daemon/src/protocol.rs` (PROTOCOL: the daemon names it in its ping
reply, and host/rtclient/machine.py refuses a daemon that speaks another)."""

from __future__ import annotations

import functools
import json
import math
import socket
import struct
from typing import Any, NamedTuple

from host.base.machines import STEWART
from kin.tilt import TiltCone

PROTOCOL = "sp2.rt/19"  # what each version added: rtcore/crates/sp2-daemon/src/protocol.rs PROTOCOL
MAX_IPC_FRAME = 8 * 1024 * 1024
KIND_JSON_CMD, KIND_BIN_POSE = 0x01, 0x02
KIND_BIN_TELEMETRY, KIND_BIN_TAPE, KIND_JSON_EVENT = 0x81, 0x82, 0x83
CMD_FREEZE_TRIM = "freeze_trim"  # IpcCommand::FreezeTrim (rtcore/crates/sp2-daemon/src/protocol.rs): a Stop's trim freeze, sent by the Stop's run (host/served/orders.py freeze_trim)
_HEADER = struct.Struct("<IB")


class _Layout(NamedTuple):
    """The binary layouts for a daemon built for `n` axes (rtcore protocol/{telemetry,tape}.rs: arrays of AXES)."""

    target: struct.Struct
    telemetry: struct.Struct
    tape: struct.Struct


@functools.cache
def _layout(n: int) -> _Layout:
    return _Layout(
        struct.Struct(f"<{n + 1}d"),
        struct.Struct(f"<d5BHB{3 * n}dd3f3QI{n + 3}dQ{n}I8Qd7QdQdIQ"),
        struct.Struct(f"<d{n}f{n}fHBB{2 * n + 1}df"),
    )


TELEMETRY_BYTES, TAPE_SAMPLE_BYTES = _layout(STEWART.n).telemetry.size, _layout(STEWART.n).tape.size
MACHINE_STATES = ("disconnected", "handshaking", "waiting_power", "off", "enabling", "on", "stopped", "fault")
BOARD_STATES: dict[int, str] = {0: "booting", 1: "off", 2: "enabling", 3: "on", 4: "stopped", 5: "fault", 6: "clearing"}
DRIVE_STATES = ("on", "off", "tripped", "clearing")
MODE_KINDS = ("Hold", "Trajectory", "PoseStream")
FLAG_LINK_UP = 1
FLAG_UNREACHABLE = 2
FLAG_LOST_POSE = 4
FLAG_STREAM_EXPIRED = 8
FLAG_TRIM_FROZEN = 16
FLAG_TRIPPED = 32
FLAG_CLEARABLE = 64
FLAG_ROTATION = 128  # the latched trip is the plate IMU's rotation guard (GuardTrip::GyroResidual)
# the telemetry's link counters in their order (then max_gap, f64), as rtcore/crates/sp2-daemon/src/link_stats.rs names them (#1325)
LINK_COUNTS = ("sent", "dropped", "status", "missed", "bad", "losses", "reconnects", "enables_acked")
# the engine's counts after them, in their order: the pose filter's crank checks (#1515), the motions `invalidate_motion` abandoned (#1325)
# the holds it re-aimed where it found the machine again (`resynced`, #1540) and the ticks the pose
# filter stood outside the error ball of the certified stream targets (`tube_exits`, sp2-core tube.rs: #1539) and the pose streams braked
# because no target came within the last one's TTL (`stream_expiries`: #1876)
ENGINE_COUNTS = (
    "crank_shortfalls",
    "crank_unverified",
    "crank_budget_out",
    "abandons",
    "resynced",
    "tube_exits",
    "stream_expiries",
)
# the moving-gyro alarm's state, by the code rtcore's `GyroState::code` sends (sp2-core machine/stewart/gyro.rs): 2 + the `Blind` reason from 2 up
GYRO_STATES = (
    "idle",
    "watching",
    "blind: window filling",
    "blind: gyro gap",
    "blind: gyro frozen",
    "blind: encoder reads unusable",
    "blind: gyro range not confirmed",
    "blind: no gyro samples",
)


class Telemetry(NamedTuple):
    t_s: float
    state: str
    board_state: str | None
    mode_kind: str
    qok: int
    flags: int
    drives: tuple[str, ...]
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
    cfg: int  # the config CRC the G474's latest STATUS reports (0: none yet): the board's, never the host's expectation (#1331)
    t_read: tuple[
        float, ...
    ]  # each drive's encoder read time in the latest STATUS, G474 s, raw (NaN: none; the qok mask is the reader's, #1327)
    board_now_s: float  # the latest STATUS's now: G474 s when it went out (NaN: none)
    board_off_s: float  # its off: the G474's least offset of the host's frames (NaN: none)
    link_s: (
        float  # the tick's link time, the clock theta_s is fit on (NaN: the daemon's clock file was unreadable; #1327)
    )
    # each leg's whole-turn relabels the daemon's turn judge found since it started, in every board state (#1507): in the frame of q_read,
    # so a relabelled read never reaches the host before its count (host/rtclient/machine.py `jumps`)
    relabels: tuple[int, ...]
    fw: int  # the firmware id the G474's latest STATUS reports (0 with no STATUS, the link down): what a recording pins (#1860)
    back: tuple[int, ...] | None = None
    spacing_violations: int = 0  # the pose filter's steps at a spacing outside its declared window: nonzero = a stream broke its bound (#1495)
    # the link's counters, as the daemon's serial thread counts them (rtcore link_stats.rs, #1325): the names and meanings the link has always had
    # so the frame's host.link reads the same on every runner
    link: dict[str, float] | None = None
    # the engine's counts (#1325): the pose filter's steps its crank check could not prove (shortfalls, unverified), its ticks whose work budget
    # ran out (#1515), and the motions a stall or a link interruption abandoned
    engine: dict[str, int] | None = None
    # the moving-gyro alarm (#1617): the plate IMU's rotation less the encoders' over its window, degrees (None: not watching), and its state
    gyro_resid_deg: float | None = None
    gyro_state: str | None = None
    # ms of link time since the daemon received the command the plate is following (sp2-core `TickOutput::aim_age_s`); None: no pose stream is
    # followed (a hold, a planned move, a machine that is not on)
    aim_age_ms: float | None = None
    # how many times the daemon's engine dropped its trim since it was made (#1995): a count nothing takes back
    trim_drops: int = 0

    @property
    def link_up(self) -> bool:
        return bool(self.flags & FLAG_LINK_UP)

    def unlinked(self) -> Telemetry:
        """This frame with nothing of the board in it, as the daemon sends one while its link is down (rt_loop/frames.rs `telemetry`)."""
        flags = self.flags & ~(FLAG_LINK_UP | FLAG_CLEARABLE)
        return self._replace(
            flags=flags, board_state=None, qok=0, drives=("off",) * len(self.drives), back=None, cfg=0, fw=0
        )

    @property
    def unreachable(self) -> bool:
        return bool(self.flags & FLAG_UNREACHABLE)

    @property
    def lost_pose(self) -> bool:
        return bool(self.flags & FLAG_LOST_POSE)

    @property
    def stream_expired(self) -> bool:
        """The last pose target outlived its TTL and no other came: the daemon braked the plate and holds it there (#1876)."""
        return bool(self.flags & FLAG_STREAM_EXPIRED)

    @property
    def trim_frozen(self) -> bool:
        return bool(self.flags & FLAG_TRIM_FROZEN)

    @property
    def tripped(self) -> bool:
        return bool(self.flags & FLAG_TRIPPED)

    @property
    def clearable(self) -> bool:
        return bool(self.flags & FLAG_CLEARABLE)

    @property
    def rotation_trip(self) -> bool:
        return self.tripped and bool(self.flags & FLAG_ROTATION)


class TapeSample(NamedTuple):
    t_s: float
    q_cmd: tuple[float, ...]  # sent command when available; otherwise the engine's pre-trim command
    q_read: tuple[float, ...]
    status_seq: int
    board_state: int
    qok: int
    t_read: tuple[
        float, ...
    ]  # each drive's encoder read time in the STATUS status_seq names, G474 s (NaN: none; #1327)
    link_s: float  # the tick's link time, as the telemetry's (NaN: unknown)
    pose: tuple[float, ...]  # engine setpoint in mm/degrees; a guard may prevent sending it
    aim_age_ms: float = math.nan  # the age of the command followed on this tick, as the telemetry's (NaN: none)


def pack_frame(kind: int, payload: bytes) -> bytes:
    if (total := 1 + len(payload)) > MAX_IPC_FRAME:
        raise ValueError(f"IPC frame exceeds MAX_IPC_FRAME ({total} > {MAX_IPC_FRAME})")
    return _HEADER.pack(total, kind) + payload


def pack_json_cmd(cmd: dict[str, Any]) -> bytes:
    return pack_frame(KIND_JSON_CMD, json.dumps(cmd, separators=(",", ":"), allow_nan=False).encode("utf-8"))


def resume_params(cone: TiltCone | None) -> dict[str, Any] | None:
    """`resume_motion`'s parameters: the tilt cone the new motion is certified for (the daemon's ConeSpec), or none."""
    if cone is None:
        return None
    return {
        "cone": {
            "home": [*map(float, cone.home[:3])],
            "pivot": [*map(float, cone.pivot)],
            "cap_deg": float(cone.cap_deg),
        }
    }


def pack_fast_target(kind: int, values: tuple[float, ...] | list[float], ttl_s: float, n: int = STEWART.n) -> bytes:
    if len(values) != n:
        raise ValueError(f"expected {n} values, got {len(values)}")
    return pack_frame(kind, _layout(n).target.pack(*values, float(ttl_s)))


def _measured(x: float) -> float | None:
    """A field the daemon sends as NaN where there is nothing to measure."""
    return None if math.isnan(x) else x


def decode_telemetry(payload: bytes, n: int = STEWART.n) -> Telemetry:
    layout = _layout(n).telemetry
    if len(payload) != layout.size:
        raise ValueError(
            f"telemetry payload length {len(payload)} != {layout.size} ({PROTOCOL}): the daemon speaks another protocol version"
        )
    v = layout.unpack(payload)
    sc = int(v[1])
    bc = int(v[2])
    mc = int(v[3])
    dp = int(v[6])
    bb = int(v[7])
    drives = tuple(DRIVE_STATES[(dp >> (2 * i)) & 0x3] for i in range(n))
    back = tuple(i for i in range(n) if (bb >> i) & 1) if (bb & 0x80) else None
    p, qc, qr = (tuple(float(x) for x in v[a : a + n]) for a in (8, 8 + n, 8 + 2 * n))
    at = 8 + 3 * n  # (theta_s)
    st, mk = (
        MACHINE_STATES[sc] if sc < len(MACHINE_STATES) else "fault",
        MODE_KINDS[mc] if mc < len(MODE_KINDS) else "Hold",
    )
    th, j50, j99, jmx = map(float, v[at : at + 4])
    t0 = float(v[0])
    qk = int(v[4])
    fl = int(v[5])
    tk, ov, tr, cfg = (int(x) for x in v[at + 4 : at + 8])
    at += 8
    t_read, (now, off, link) = tuple(map(float, v[at : at + n])), map(float, v[at + n : at + n + 3])
    at += n + 3
    sv = int(v[at])
    relabels = tuple(int(x) for x in v[at + 1 : at + 1 + n])
    at += 1 + n
    link_counts: dict[str, float] = {k: int(x) for k, x in zip(LINK_COUNTS, v[at : at + 8], strict=True)}
    link_counts["max_gap"] = float(v[at + 8])
    engine: dict[str, int] = dict(zip(ENGINE_COUNTS, (int(x) for x in v[at + 9 : at + 16]), strict=True))
    gyro_resid, gyro_code, aim_age, fw, trim_drops = v[at + 16 :]
    gyro_code = int(gyro_code)
    return Telemetry(
        t0,
        st,
        BOARD_STATES.get(bc),
        mk,
        qk,
        fl,
        drives,
        p,
        qc,
        qr,
        th,
        j50,
        j99,
        jmx,
        tk,
        ov,
        tr,
        cfg,
        t_read,
        now,
        off,
        link,
        relabels,
        int(fw),
        back,
        sv,
        link_counts,
        engine,
        _measured(gyro_resid),
        GYRO_STATES[gyro_code] if gyro_code < len(GYRO_STATES) else f"unknown gyro state {gyro_code}",
        _measured(aim_age),
        int(trim_drops),
    )


def decode_tape_batch(payload: bytes, n: int = STEWART.n) -> list[TapeSample]:
    layout = _layout(n).tape
    if len(payload) % layout.size != 0:
        raise ValueError(
            f"tape batch length {len(payload)} not multiple of {layout.size} ({PROTOCOL}): the daemon speaks another protocol version"
        )
    rows = (layout.unpack_from(payload, off) for off in range(0, len(payload), layout.size))
    at = 2 * n + 4  # (t_read)
    return [
        TapeSample(
            float(v[0]),
            tuple(map(float, v[1 : 1 + n])),
            tuple(map(float, v[1 + n : 1 + 2 * n])),
            int(v[2 * n + 1]),
            int(v[2 * n + 2]),
            int(v[2 * n + 3]),
            tuple(map(float, v[at : at + n])),
            float(v[at + n]),
            tuple(map(float, v[at + n + 1 : at + 2 * n + 1])),
            float(v[at + 2 * n + 1]),
        )
        for v in rows
    ]


def recv_exact(sock: socket.socket, n: int) -> bytes | None:
    buf, got = bytearray(n), 0
    view = memoryview(buf)
    while got < n:
        if (chunk := sock.recv_into(view[got:])) == 0:
            if got == 0:
                return None
            raise EOFError(f"truncated IPC frame ({got}/{n} bytes)")
        got += chunk
    return bytes(buf)


def read_frame(sock: socket.socket) -> tuple[int, bytes] | None:
    if (hdr := recv_exact(sock, 4)) is None:
        return None
    if not 1 <= (total := struct.unpack("<I", hdr)[0]) <= MAX_IPC_FRAME:
        raise ValueError(f"invalid IPC frame length {total}")
    if (body := recv_exact(sock, total)) is None:
        raise EOFError("EOF inside IPC frame body")
    return body[0], body[1:]
