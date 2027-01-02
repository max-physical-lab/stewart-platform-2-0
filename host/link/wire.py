"""The PC <-> G474 USB wire (docs/hardware/controller-g474.md §5): the one codec both ends use.

host/link/usb.py's simulated link carries Python objects (a crank-angle row and its host tag down, a
host/base/linkvocab.py Status up) with its latency, losses and jitter; this module is those same two payloads
as bytes, for a real byte stream (a CDC serial port, or the pty of host/emu/emulator.py). The host side
(host/rtclient/machine.py), the emulated G474 (host/emu/emulator.py, which runs the C firmware) and the C firmware (`firmware/g474/`, on main since
e709d925) are the users; the format is only here. tests/fixtures/wire_frames.json
holds one golden frame (hex, and the fields it encodes) per message type: a C implementation tests against the same
vectors (tests/test_wire_golden_frames.py is the Python side).

Framing: COBS (consistent-overhead byte stuffing) so 0x00 never appears inside a frame and ends it: a
reader that joins a stream mid-frame, or sees a corrupted one, is back in step at the next 0x00.
A frame is  COBS(type u8, payload, crc16 u16)  0x00,  all little-endian, crc16 = CRC-16/CCITT-FALSE
(poly 0x1021, init 0xFFFF, no reflection, no final xor; check value 0x29B1 for b"123456789") over type + payload.
COBS is the canonical one (a run of 254 non-zero bytes is 0xFF + the 254 bytes, with no extra 0x01 after it when the
data ends there). At most MAX_FRAME bytes before COBS; a longer or
corrupt frame is dropped and counted (`Decoder.bad`), never half-parsed.

Down (PC -> G474), one TARGET every host tick (800 Hz):
  0x01 TARGET  tag i64 µs (the host clock at the frame's tick: g474-delivery.md §2) + q 6 x f32 (crank rad)
  0x02 POWER   seq u16, action u8 (ACTIONS: enable release stop clear reboot inject), and for `reboot` only leg u8 (0-5, the
               leg whose drive is rebooted: allowed only in off/fault)           -> REPLY
               (3 bytes of payload, or 4 for reboot; any other length or a leg > 5 is not a frame)
  0x03 CONFIG  seq u16, addr 6 x u8, sign 6 x i8, turns 6 x i16, current 6 x u16 mA [, ref mask u8, q_ref 6 x f32]   -> REPLY
               (wire rev 2: the optional tail names, per leg, the crank angle the host last saw it at rest at, rad, the G474's frame;
               a boot picks the whole turn of a leg nearest it instead of reading it from the window `turns` gives. Not in the
               crc below. A G474 of rev 1 drops the longer frame, so the host sends the tail only when it has a reference.)
               (host/cal/calib.py: CAN address of each leg, which way +q turns it, the homing turn count, the drive's
               working current (0x83, no-save form, written at the boot's provisioning: CURRENT_MIN..CURRENT_MAX);
               the G474 applies it and reports crc32 of the 36 bytes after `seq` (<6B6b6h6H) in every STATUS: `cfg`)
               CONFIG RULE: the G474 answers CONFIG ok=0 (text: why) unless its state is `off` or `booting`, and then
               changes nothing. A map changed under powered drives would move a crank by a turn (22.5 deg) or turn a
               leg the wrong way on the next TARGET. The host therefore waits for the first STATUS, and sends CONFIG
               only to an `off`/`booting` G474 that reports another `cfg`; to a powered one reporting another `cfg`
               it refuses to connect (the operator stops and releases it, or power-cycles it).
  0x04 ORIGIN  seq u16, turns 6 x i16 (NO_TURN: that leg is left alone)                         -> REPLY
               The live re-zero of crank turns (host/calrun/rezero.py): "leg i's whole turn, in the frame you report, is k". The G474
               sets that leg's q to (q mod one 22.5 deg turn) + k turns, moving its offset and slew base with it, so what the drive is
               told is unchanged and nothing moves; its `turns` (and the CRC in STATUS.cfg) become k, which is what a boot at this pose
               needs. Absolute, so asking again is harmless. Allowed only while no leg is driven: `off`, or `stopped`.
  0x05 AUX     seq u16, body u8 length + ASCII (≤ AUX_TEXT)                                       -> REPLY
               A line for the ESP32-C3 on USART3 (firmware/g474/core/fw_aux.h): the G474 sends `$<body>*HH\r\n` without reading it, and
               answers ok once it is queued, or why not (no link, a body with `$`, `*` or a non-printable character, its buffer full).
  0x06 FAN     seq u16, level u16 (per mille of the fan's run window, 0 off, 0xFFFF = only ask)                                 -> FANST
               The cooling fan on PC7 (LR7843 low-side gate, 25 kHz PWM, TIM8 CH2; firmware/g474/core/fw_fan.c). The window (an 11-18 % duty, the fan does
               nothing under 11 % and saturates near 18 %) and the start-up kick (a start from off to under 16 % runs 16 % for 1 s first) are the
               firmware's: this frame says only where in the window. A level above 1000 (and not 0xFFFF) is answered by a REPLY ok=0 and changes nothing.
               The fan is no safety device: any machine state takes it, a reset leaves it off.
  0x07 MPWR    seq u16, level u8 (0 off, 1 on, 0xFF = only ask)                                                                  -> MPWRST
               The 24 V to the drives: the MOSFET gate on PE4 (firmware/g474/core/fw_mpwr.c). OFF is accepted in every state and is the no-reply fault at once
               (the drives are unpowered); ON when off and the off-dwell has passed (FW_MPWR_DWELL_S); a refusal is a REPLY ok=0. The boot is OFF.
  0x09 MOTION  seq u16, epoch u32 (the host-silence hold it ends: HEALTH quiet's count)                              -> REPLY
               The host's explicit request for a new motion (SC3, #1199): a hold ends by it, Release or Stop, never by the stream coming back.
  0x08 LIGHT   seq u16, level u16 (the duty per mille, 0 off, 0xFFFF = only ask)                                               -> LIGHTST
               The lamp beside the camera on PE3 (a MOSFET gate, 2 kHz PWM, TIM20 CH2; firmware/g474/src/hal_pwm.c). A level above 1000 (and not 0xFFFF)
               is answered by a REPLY ok=0 and changes nothing. Any machine state takes it; a reset leaves it off.
Up (G474 -> PC), one STATUS every F5 timer tick (800 Hz) whether or not the PC talks:
  0x81 STATUS  seq u16 (counts, wraps: a gap is a lost frame), state u8 (STATES), flags u8 (bit 0 clearable; bit 1 the G474 runs the drive
               heartbeat, and then bit 2 + i = leg i's drive is back; see below),
               fw u32 (the firmware's source hash: lessons-from-1.0 E), cfg u32, now i64 µs and off i64 µs
               (host/base/linkvocab.py Status.now, .off: the G474's clock and its least offset of the host's tags),
               t 6 x i64 µs (each drive's last read, G474 time), q 6 x f32 (crank rad), drives 6 x u8
               (DRIVES), tgt u16, ack u16, qok u8, fault: u8 length + UTF-8 (≤ 200 bytes)
               qok: bit i set = leg i's `q` (and `t`) is a valid crank angle. After an unsafe reset (watchdog, lockup) the
               G474 may not know the true positions: for the legs it does not know it sends NaN q and t (the C firmware, fw_status), and their q is not a pose.
               Drive heartbeat (#412, firmware/g474/core/fw_ping.c): the layer next to the drives is the one that notices a drive coming back. While the
               machine is off or in fault, a leg with no crank angle (qok 0) is asked its version at ~2 Hz (a leg that is booted is read by the read
               slots all the time), and a drive heard from within FW_BACK_WINDOW is `back`: bit 2 + i of flags. The host acts on it (it releases what
               came up enabled and POWER reboots the leg: host/served/realreprobe.py) and does not probe by rebooting; bit 1 is its capability: a
               firmware without it never sets bit 1, a reader without it reads bit 0 only, so both ends are additive (Status.back: None, no heartbeat).
               tgt: how many TARGET frames the G474 has applied (a valid frame it took into its trajectory), mod 65536.
               ack: the seq of the last POWER, CONFIG or ORIGIN it processed (answered or refused). They are the host's proof
               that it is heard: TARGETs sent but `tgt` standing still, or a command whose `ack` never arrives, is a deaf
               G474 (USB receive hung) whatever its STATUS otherwise says. The fixed fields come first, the text last.
  0x82 REPLY   seq u16 (of the POWER, CONFIG, ORIGIN, AUX or a refused FAN), ok u8, text u8 length + UTF-8 (a refusal's reason)
  0x84 AUXLINE seq u16, body u8 length + ASCII: a good line from the ESP32-C3 that is not its `ESP,` heartbeat (checksum checked,
               `$` and `*HH` cut). seq counts these lines on the G474: a gap is one the USB could not take.
  0x87 LIGHTST seq u16 (of the LIGHT), level u16 (the lamp's duty per mille now)
  0x85 FANST   seq u16 (of the FAN), level u16, pm u16 (the duty that level is, per mille of the period), duty u16 (the duty on the pin now: the
               kick's while it runs), kick u8. HEALTH carries the same fields as its last tail (level, pm, duty, kick; no seq): a firmware that has
               the fan sends it and an older one does not (HealthMsg.fan: None), which is how the host knows the capability. HEALTH is read by length
               (each older layout still decodes, with None for what it lacks), so a host from before the fan drops a fan firmware's HEALTH as `bad`, as it
               did when each earlier tail came: host and firmware are shipped together.
  0x86 MPWRST  seq u16 (of the MPWR), on u8, ms u32 (since it last changed), dwell_ms u16 (the off-dwell left). HEALTH carries the same fields as a tail after the
               fan's (on, ms, dwell_ms; no seq); a firmware without the motor supply sends neither (mpwr: None). Wire rev 3: then the ambiguity tail, host/link/wirehealth.py.
  0x88 FDIAG   n u16 (diagnoses since boot), leg u8, end u8 (DIAG_ENDS), hold u8 (DIAG_HOLDS: what the end ordered, not what was seen on the bus),
               t i64 µs (the fault) and done i64 µs (the diagnosis' end),
               command f32, read f32, origin f32 (crank deg: the command and the last position read at the fault, 0x35 as a crank angle, NaN none),
               count u8, then per register: code u8, asked i64 µs, answered i64 µs (NONE_US: never sent; no answer), len u8, data 6 x u8 (the first
               `len` are the drive's, between the reply's code and CRC: signed in the drive's own direction, not the crank's). What the G474 read of the
               drive that stopped following F5 (#1866, fw_boot.c): the fault text has room for some of it only. Sent when the diagnosis is over, then
               each second while its fault stands (the same n and t): nothing answers it. A host from before it counts each as one `bad` frame and reads
               every other frame as before; a board from before it sends none.
STATUS is a FIXED 800 Hz in every state (controller-g474.md §5; the CAN side has no rate tiers): the host reads
50 ms (40 reports) of STATUS silence as a lost link.
The PC's silence is the G474's to watch: no valid frame from the PC for 250 ms while `on` -> host_quiet: the drives hold where they stand, for good (#953).
Times are integer microseconds (int64: the G474's TIM2 extended in software, the host's monotonic clock);
NONE_US stands for "none yet" (Status NaN). Angles are float32 (NaN: the drive is not read yet).
"""

from __future__ import annotations

import functools
import math
import struct
from typing import NamedTuple

import numpy as np

from . import wirediag, wirefan, wirehealth, wirelight, wirempwr
from .wireframe import MAX_FRAME, WireError, cobs_decode, cobs_encode, crc16, frame, from_us, to_us  # noqa: F401 — the codec's framing, re-exported

from host.base.currents import (  # noqa: F401 — kept so wire.CURRENT_* still resolve (host/base/currents.py owns them)
    CURRENT_DEFAULT,
    CURRENT_MAX,
    CURRENT_MIN,
)
from host.base.linkvocab import (  # noqa: F401 — kept so wire.<name> still resolves for the vocabulary (host/base/linkvocab.py owns it)
    ACTIONS,
    AUX_NEVER,
    AUX_TEXT,
    DRIVES,
    LEG_ACTIONS,
    MAX_TEXT,
    N,
    NO_TURN,
    NONE_US,
    QREF_MAX,
    RESETS,
    ST_BACK_SHIFT,
    ST_PINGS,
    STATES,
    T_CONFIG,
    T_HEALTH,
    T_ORIGIN,
    T_AUX,
    T_AUXLINE,
    T_FAN,
    T_FANST,
    T_FDIAG,
    T_LIGHT,
    T_LIGHTST,
    T_MOTION,
    T_MPWR,
    T_MPWRST,
    T_POWER,
    T_REPLY,
    T_STATUS,
    T_TARGET,
    AuxCmd,
    AuxLine,
    ConfigCmd,
    DiagRead,
    FAN_LEVEL_MAX,
    FAN_QUERY,
    LIGHT_LEVEL_MAX,
    LIGHT_QUERY,
    FanCmd,
    FanState,
    FollowDiag,
    LightCmd,
    LightState,
    MPWR_OFF,
    MPWR_ON,
    MPWR_QUERY,
    MotionCmd,
    MpwrCmd,
    MpwrState,
    HealthMsg,
    OriginCmd,
    PowerCmd,
    Reply,
    StatusMsg,
    Target,
    Status,
    aux_body_ok,
    config_crc,
    config_wiring,
)
from host.base.fwcfg import (  # noqa: F401 — kept so wire.QOK_ALL still resolves (host/base/fwcfg.py owns it)
    QOK_ALL,
    STEWART,
    MachineDef,
)

# One Struct per layout: encode and decode take every size and offset from these, so no byte count is written twice.
_SEQ = struct.Struct("<H")
_CRC = struct.Struct("<H")  # the frame's trailing CRC-16
_POWER = struct.Struct("<HB")  # seq, action code
_POWER_LEG = struct.Struct("<HBB")  # seq, action code, leg (reboot)
_MOTION = struct.Struct("<HI")  # seq, epoch (HEALTH quiet's count)
_STATUS_HEAD = struct.Struct("<HBBIIqq")  # seq, state, flags, fw, cfg, now, off
_REPLY = struct.Struct("<HB")  # seq, ok
_AUX = struct.Struct("<HB")  # AUX / AUXLINE: seq, the body's length


class _Layout(NamedTuple):
    """The layouts whose size is the machine's."""

    target: struct.Struct  # tag µs, q
    config_ref: struct.Struct  # the CONFIG tail (wire rev 2): mask, q_ref
    origin: struct.Struct  # seq, turns
    status_body: struct.Struct  # t, q, drives, tgt, ack, qok


@functools.cache
def _layout(m: MachineDef) -> _Layout:
    n = m.n
    return _Layout(
        struct.Struct(f"<q{n}f"),
        struct.Struct(f"<B{n}f"),
        struct.Struct(f"<H{n}h"),
        struct.Struct(f"<{n}q{n}f{n}BHHB"),
    )


def _text(s: str | None) -> bytes:
    raw = (s or "").encode("utf-8")[:MAX_TEXT]
    raw = raw.decode("utf-8", "ignore").encode("utf-8")  # (a cut inside a character: dropped whole)
    return bytes([len(raw)]) + raw


def _read_text(b: bytes, at: int) -> tuple[str, int]:
    if at >= len(b) or at + 1 + b[at] > len(b):
        raise WireError("text runs past the frame")
    n = b[at]
    return b[at + 1 : at + 1 + n].decode("utf-8", "replace"), at + 1 + n


# ---- encode ----
def encode(msg, m: MachineDef = STEWART) -> bytes:
    """The frame of `msg` on machine `m`'s wire."""
    try:
        return _encode(msg, m)
    except (struct.error, OverflowError) as e:
        raise WireError(f"{type(msg).__name__}: a field out of range ({e})") from e


def _encode(msg, m: MachineDef) -> bytes:
    if isinstance(msg, HealthMsg):
        return _encode_health(msg, m)
    if isinstance(msg, Target):
        return _encode_target(msg, m)
    if isinstance(msg, PowerCmd):
        return _encode_power(msg, m)
    if isinstance(msg, ConfigCmd):
        return _encode_config(msg, m)
    if isinstance(msg, OriginCmd):
        return _encode_origin(msg, m)
    if isinstance(msg, StatusMsg):
        return _encode_status(msg, m)
    if isinstance(msg, Reply):
        return _encode_reply(msg)
    if isinstance(msg, (AuxCmd, AuxLine)):
        return _encode_aux(msg)
    if isinstance(msg, FanCmd | FanState):
        return wirefan.encode(msg)
    if isinstance(msg, LightCmd | LightState):
        return wirelight.encode(msg)
    if isinstance(msg, MotionCmd):
        return _encode_motion(msg)
    if isinstance(msg, MpwrCmd | MpwrState):
        return wirempwr.encode(msg)
    if isinstance(msg, FollowDiag):
        return wirediag.encode(msg, m)
    raise WireError(f"cannot encode {type(msg).__name__}")


def _encode_motion(msg: MotionCmd) -> bytes:
    """The host's explicit request for a new motion, naming the host-silence hold it ends (SC3, #1199)."""
    return frame(T_MOTION, _MOTION.pack(msg.seq, msg.epoch))


def _decode_motion(p: bytes) -> MotionCmd:
    seq, epoch = _MOTION.unpack(p)
    return MotionCmd(seq, epoch)


def _encode_health(msg: HealthMsg, m: MachineDef) -> bytes:
    return frame(T_HEALTH, wirehealth.encode_body(msg, m))


def _encode_target(msg: Target, m: MachineDef) -> bytes:
    q = np.asarray(msg.q, float)
    if q.shape != (m.n,) or not np.isfinite(q).all():
        raise WireError(
            f"target: {m.n} finite crank angles, not {q.tolist()}"
        )  # (a NaN or inf never goes down to a drive)
    return frame(T_TARGET, _layout(m).target.pack(to_us(msg.tag), *q))


def _encode_power(msg: PowerCmd, m: MachineDef) -> bytes:
    if msg.action not in ACTIONS:
        raise WireError(f"power {msg.action!r}: one of {ACTIONS}")
    code = ACTIONS.index(msg.action) + 1
    if msg.action in LEG_ACTIONS:
        if msg.leg is None or not 0 <= msg.leg < m.n:
            raise WireError(f"power {msg.action}: needs a leg 0-{m.n - 1}, not {msg.leg!r}")
        return frame(T_POWER, _POWER_LEG.pack(msg.seq, code, msg.leg))
    if msg.leg is not None:
        raise WireError(f"power {msg.action} takes no leg")
    return frame(T_POWER, _POWER.pack(msg.seq, code))


def _encode_config(msg: ConfigCmd, m: MachineDef) -> bytes:
    body = _SEQ.pack(msg.seq) + config_wiring(m.n).pack(*msg.addr, *msg.sign, *msg.turns, *msg.current)
    if msg.q_ref is not None:  # wire rev 2's tail: mask u8, q_ref 6 x f32 (0 where the mask is clear)
        bound = [(m.max_turns + 1) * 2 * math.pi / r for r in m.ratio]  # what fw_config_ref accepts
        if len(msg.q_ref) != m.n or any(
            x is not None and not (math.isfinite(x) and abs(x) <= hi) for x, hi in zip(msg.q_ref, bound, strict=True)
        ):
            raise WireError(f"config q_ref: {m.n} entries, each None or finite within +-{max(bound):.3g} rad")
        body += _layout(m).config_ref.pack(
            sum(1 << i for i, x in enumerate(msg.q_ref) if x is not None), *(0.0 if x is None else x for x in msg.q_ref)
        )
    return frame(T_CONFIG, body)


def _encode_origin(msg: OriginCmd, m: MachineDef) -> bytes:
    return frame(T_ORIGIN, _layout(m).origin.pack(msg.seq, *msg.turns))


def _encode_status(msg: StatusMsg, m: MachineDef) -> bytes:
    st = msg.status
    flags = 1 if st.clearable else 0
    if (
        st.back is not None
    ):  # (the drive heartbeat: bit ST_PINGS says it runs, the bits above are the legs back; None writes the layout before #412)
        if any(not 0 <= i < m.n for i in st.back):
            raise WireError(f"status: back legs {st.back!r} are not in 0-{m.n - 1}")
        flags |= ST_PINGS | sum(1 << (ST_BACK_SHIFT + i) for i in set(st.back))
    if st.state not in STATES or len(st.drives) not in (0, m.n) or any(d not in DRIVES for d in st.drives):
        raise WireError(f"status: state {st.state!r} / drives {st.drives!r} not on the wire")
    drives = [DRIVES.index(d) for d in st.drives] or [DRIVES.index("off")] * m.n
    head = _STATUS_HEAD.pack(msg.seq, STATES.index(st.state), flags, msg.fw, msg.cfg, to_us(st.now), to_us(st.off))
    body = _layout(m).status_body.pack(
        *(to_us(t) for t in st.t), *np.asarray(st.q, float), *drives, msg.tgt, msg.ack, msg.qok
    )
    return frame(T_STATUS, head + body + _text(st.fault))


def _encode_reply(msg: Reply) -> bytes:
    return frame(T_REPLY, _REPLY.pack(msg.seq, 1 if msg.ok else 0) + _text(msg.text))


# ---- decode ----
def decode(raw: bytes, m: MachineDef = STEWART):
    """One frame's COBS body (the bytes before its 0x00) on machine `m`'s wire -> a message. WireError if it is not one."""
    body = cobs_decode(raw)
    if len(body) < 3 or len(body) > MAX_FRAME:
        raise WireError(f"frame of {len(body)} bytes")
    if _CRC.unpack(body[-2:])[0] != crc16(body[:-2]):
        raise WireError("bad CRC")
    kind, p = body[0], body[1:-2]
    try:
        return _decode(kind, p, m)
    except struct.error as e:
        raise WireError(f"type 0x{kind:02x}: body does not parse ({e})") from e


def _decode(kind: int, p: bytes, m: MachineDef = STEWART):
    decoder = _DECODERS.get(kind)
    if decoder is None:
        raise WireError(f"unknown frame type 0x{kind:02x}")
    return decoder(p, m) if kind in _BY_MACHINE else decoder(p)


def _decode_target(p: bytes, m: MachineDef) -> Target:
    tag, *q = _layout(m).target.unpack(p)
    return Target(from_us(tag), np.array(q, float))


def _decode_power(p: bytes, m: MachineDef) -> PowerCmd:
    seq, code = _POWER.unpack(p[: _POWER.size])
    if not 1 <= code <= len(ACTIONS):
        raise WireError(f"power action code {code}")
    action = ACTIONS[code - 1]
    if action in LEG_ACTIONS:
        if len(p) != _POWER_LEG.size or p[_POWER.size] >= m.n:
            raise WireError(f"power {action}: want one leg index 0-{m.n - 1}")
        return PowerCmd(seq, action, p[_POWER.size])
    if len(p) != _POWER.size:
        raise WireError(f"power {action}: trailing bytes")
    return PowerCmd(seq, action)


def _decode_config(p: bytes, m: MachineDef) -> ConfigCmd:
    wiring, config_ref, n = config_wiring(m.n), _layout(m).config_ref, m.n
    n0 = _SEQ.size + wiring.size
    if len(p) not in (n0, n0 + config_ref.size):
        raise WireError(f"config: {len(p)} bytes of payload")
    (seq,) = _SEQ.unpack(p[: _SEQ.size])
    rest = wiring.unpack(p[_SEQ.size : n0])
    ref = None
    if len(p) > n0:
        mask, *qs = config_ref.unpack(p[n0:])
        if mask >> n:
            raise WireError(f"config q_ref mask 0x{mask:02x}")
        ref = tuple(q if mask >> i & 1 else None for i, q in enumerate(qs))
    addr, sign, turns, current = (tuple(rest[k * n : (k + 1) * n]) for k in range(4))
    return ConfigCmd(seq, addr, sign, turns, current, ref)


def _decode_origin(p: bytes, m: MachineDef) -> OriginCmd:
    seq, *turns = _layout(m).origin.unpack(p)
    return OriginCmd(seq, tuple(turns))


def _decode_status(p: bytes, m: MachineDef) -> StatusMsg:
    body, n = _layout(m).status_body, m.n
    h, b = _STATUS_HEAD.size, _STATUS_HEAD.size + body.size
    seq, state, flags, fw, cfg, now, off = _STATUS_HEAD.unpack(p[:h])
    vals = body.unpack(p[h:b])
    text, end = _read_text(p, b)
    if end != len(p) or state >= len(STATES) or max(vals[2 * n : 3 * n]) >= len(DRIVES):
        raise WireError("status fields out of range")

    st = Status(
        np.array([from_us(t) for t in vals[:n]]),
        np.array(vals[n : 2 * n], float),
        STATES[state],
        tuple(DRIVES[d] for d in vals[2 * n : 3 * n]),
        text or None,
        bool(flags & 1),
        from_us(now),
        from_us(off),
        tuple(i for i in range(n) if flags >> (ST_BACK_SHIFT + i) & 1) if flags & ST_PINGS else None,
    )
    return StatusMsg(seq, st, fw, cfg, *vals[3 * n :])


def _decode_health(p: bytes, m: MachineDef) -> HealthMsg:
    return wirehealth.decode_body(p, m)


def _encode_aux(msg: AuxCmd | AuxLine) -> bytes:
    if not aux_body_ok(msg.text):
        raise WireError(f"aux line {msg.text!r}: 1-{AUX_TEXT} printable ASCII characters, no $ or *")
    body = msg.text.encode("ascii")
    return frame(T_AUX if isinstance(msg, AuxCmd) else T_AUXLINE, _AUX.pack(msg.seq, len(body)) + body)


def _decode_aux(p: bytes, kind: type) -> AuxCmd | AuxLine:
    seq, n = _AUX.unpack(p[: _AUX.size])
    text = p[_AUX.size :].decode("ascii", errors="replace")
    if n != len(p) - _AUX.size or not aux_body_ok(text):
        raise WireError(f"{kind.__name__}: a bad body")
    return kind(seq, text)


def _decode_reply(p: bytes) -> Reply:
    seq, ok = _REPLY.unpack(p[: _REPLY.size])
    text, end = _read_text(p, _REPLY.size)
    if end != len(p):
        raise WireError("reply: trailing bytes")
    return Reply(seq, bool(ok), text)


_DECODERS = {
    T_TARGET: _decode_target,
    T_POWER: _decode_power,
    T_CONFIG: _decode_config,
    T_ORIGIN: _decode_origin,
    T_STATUS: _decode_status,
    T_HEALTH: _decode_health,
    T_REPLY: _decode_reply,
    T_AUX: lambda p: _decode_aux(p, AuxCmd),
    T_AUXLINE: lambda p: _decode_aux(p, AuxLine),
    T_FAN: wirefan.decode_cmd,
    T_FANST: wirefan.decode_state,
    T_LIGHT: wirelight.decode_cmd,
    T_LIGHTST: wirelight.decode_state,
    T_MOTION: _decode_motion,
    T_MPWR: wirempwr.decode_cmd,
    T_MPWRST: wirempwr.decode_state,
    T_FDIAG: wirediag.decode,
}
_BY_MACHINE = (T_TARGET, T_POWER, T_CONFIG, T_ORIGIN, T_STATUS, T_HEALTH, T_FDIAG)  # their layouts are the machine's


class Decoder:
    """A byte stream -> messages. `feed` takes whatever arrived (any split); a frame that does not parse
    is dropped and counted in `bad`; `frames` counts those that did."""

    def __init__(self, m: MachineDef = STEWART):
        self.m = m
        self.buf = bytearray()
        self.frames = self.bad = 0

    def feed(self, data: bytes) -> list:
        out = []
        self.buf += data
        while (i := self.buf.find(0)) >= 0:
            raw, del_to = bytes(self.buf[:i]), i + 1
            del self.buf[:del_to]
            if not raw:
                continue  # (an empty frame: back-to-back delimiters)
            try:
                out.append(decode(raw, self.m))
                self.frames += 1
            except WireError:
                self.bad += 1
        if len(self.buf) > 2 * MAX_FRAME:  # no delimiter in a frame's length: noise, dropped
            self.buf.clear()
            self.bad += 1
        return out
