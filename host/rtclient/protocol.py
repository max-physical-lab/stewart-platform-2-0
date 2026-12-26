"""`sp2.rt/20` IPC binary + JSON wire codec matching `rtcore/crates/sp2-daemon/src/protocol.rs` (PROTOCOL: the daemon names it in its ping
reply, and host/rtclient/machine.py refuses a daemon that speaks another)."""

from __future__ import annotations

import json
import math
import socket
import struct
from typing import Any, NamedTuple

from kin.tilt import TiltCone

PROTOCOL = "sp2.rt/20"  # what each version added: rtcore/crates/sp2-daemon/src/protocol.rs PROTOCOL
MAX_IPC_FRAME = 8 * 1024 * 1024
KIND_JSON_CMD, KIND_BIN_POSE = 0x01, 0x02
KIND_BIN_TELEMETRY, KIND_BIN_TAPE, KIND_JSON_EVENT = 0x81, 0x82, 0x83
CMD_FREEZE_TRIM = "freeze_trim"  # IpcCommand::FreezeTrim (rtcore/crates/sp2-daemon/src/protocol.rs): a Stop's trim freeze, sent by the Stop's run (host/served/orders.py freeze_trim)
_HEADER, _FAST_TARGET = struct.Struct("<IB"), struct.Struct("<7d")
_TELEM, _TAPE_SAMPLE = struct.Struct("<d5BHB18dd3f3QI9dQ6I8Qd7QdQdIQ"), struct.Struct("<d6f6fHBB13df")
TELEMETRY_BYTES, TAPE_SAMPLE_BYTES = _TELEM.size, _TAPE_SAMPLE.size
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
# the moving-gyro alarm's state, by the code rtcore's `GyroState::code` sends (sp2-core engine/gyro.rs): 2 + the `Blind` reason from 2 up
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
    # ms since the exposure the target answers, or adoption for a target without feedback (link time). None: no pose stream is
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
        return self._replace(flags=flags, board_state=None, qok=0, drives=("off",) * 6, back=None, cfg=0, fw=0)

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


def pack_fast_target(
    kind: int, values: tuple[float, ...] | list[float], ttl_s: float, exposure_s: float | None = None
) -> bytes:
    """Pose and receipt TTL, with the exposure in daemon link seconds for a feedback target."""
    if len(values) != 6:
        raise ValueError(f"expected 6 values, got {len(values)}")
    payload = _FAST_TARGET.pack(*values, float(ttl_s))
    if exposure_s is not None:
        if not math.isfinite(exposure_s):
            raise ValueError("cannot time a balance target: restore the daemon link clock before balancing")
        payload += struct.pack("<d", exposure_s)
    return pack_frame(kind, payload)


def _measured(x: float) -> float | None:
    """A field the daemon sends as NaN where there is nothing to measure."""
    return None if math.isnan(x) else x


def decode_telemetry(payload: bytes) -> Telemetry:
    if len(payload) != TELEMETRY_BYTES:
        raise ValueError(
            f"telemetry payload length {len(payload)} != {TELEMETRY_BYTES} ({PROTOCOL}): the daemon speaks another protocol version"
        )
    v = _TELEM.unpack(payload)
    sc = int(v[1])
    bc = int(v[2])
    mc = int(v[3])
    dp = int(v[6])
    bb = int(v[7])
    drives = tuple(DRIVE_STATES[(dp >> (2 * i)) & 0x3] for i in range(6))
    back = tuple(i for i in range(6) if (bb >> i) & 1) if (bb & 0x80) else None
    p, qc, qr = (tuple(float(x) for x in v[a : a + 6]) for a in (8, 14, 20))
    st, mk = (
        MACHINE_STATES[sc] if sc < len(MACHINE_STATES) else "fault",
        MODE_KINDS[mc] if mc < len(MODE_KINDS) else "Hold",
    )
    th, j50, j99, jmx = map(float, v[26:30])
    t0 = float(v[0])
    qk = int(v[4])
    fl = int(v[5])
    tk = int(v[30])
    ov = int(v[31])
    tr = int(v[32])
    cfg = int(v[33])
    t_read, now, off, link = tuple(map(float, v[34:40])), float(v[40]), float(v[41]), float(v[42])
    sv = int(v[43])
    relabels = tuple(int(x) for x in v[44:50])
    link_counts: dict[str, float] = {k: int(x) for k, x in zip(LINK_COUNTS, v[50:58], strict=True)}
    link_counts["max_gap"] = float(v[58])
    engine: dict[str, int] = dict(zip(ENGINE_COUNTS, (int(x) for x in v[59:66]), strict=True))
    gyro_code = int(v[67])
    fw = int(v[69])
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
        fw,
        back,
        sv,
        link_counts,
        engine,
        _measured(v[66]),
        GYRO_STATES[gyro_code] if gyro_code < len(GYRO_STATES) else f"unknown gyro state {gyro_code}",
        _measured(v[68]),
        int(v[70]),
    )


def decode_tape_batch(payload: bytes) -> list[TapeSample]:
    if len(payload) % TAPE_SAMPLE_BYTES != 0:
        raise ValueError(
            f"tape batch length {len(payload)} not multiple of {TAPE_SAMPLE_BYTES} ({PROTOCOL}): the daemon speaks another protocol version"
        )
    rows = (_TAPE_SAMPLE.unpack_from(payload, off) for off in range(0, len(payload), TAPE_SAMPLE_BYTES))
    return [
        TapeSample(
            float(v[0]),
            tuple(map(float, v[1:7])),
            tuple(map(float, v[7:13])),
            int(v[13]),
            int(v[14]),
            int(v[15]),
            tuple(map(float, v[16:22])),
            float(v[22]),
            tuple(map(float, v[23:29])),
            float(v[29]),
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
