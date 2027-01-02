"""The firmware's wire encoders, CRC, COBS and bit timing (hwc/motor/emu/c/sim_app.c) for the Stewart's tests, which compare
them with hwc/motor/wire.py."""

from __future__ import annotations

import ctypes as C
import math
from dataclasses import dataclass

from host.base.machines import N
from hwc.motor import wire
from hwc.motor.emu import app, can
from hwc.motor.fwcfg import MachineDef

from .corebuild import BUILD, build_of

L = app.codec(BUILD)


DRIVE_C = {
    "off": 0,
    "on": 1,
    "tripped": 2,
    "clearing": 3,
}  # firmware/g474/core/fw_core.h fw_dv: the firmware's own order


def crc16(b: bytes) -> int:
    return L.fw_crc16(b, len(b))


def crc32(b: bytes) -> int:
    return L.fw_crc32(b, len(b))


def cobs_encode(b: bytes) -> bytes:
    out = C.create_string_buffer(len(b) + len(b) // 254 + 2)
    n = L.fw_cobs_encode(b, len(b), out)
    return out.raw[:n]


def cobs_decode(b: bytes) -> bytes | None:
    out, ok = C.create_string_buffer(len(b) + 2), C.c_bool()
    n = L.fw_cobs_decode(b, len(b), out, C.byref(ok))
    return out.raw[:n] if ok.value else None


def bittime(clk: int, rate: int | None = None, sample: float = 0.8) -> app.BitTime | None:
    """The bit timing for `rate` bit/s (default: the bus's CAN_BIT_RATE, read at call time: hwc/motor/emu/can.py is its one owner)."""
    bt = app.BitTime()
    rate = int(can.CAN_BIT_RATE) if rate is None else rate
    return bt if L.fw_bittime_choose(clk, rate, sample, C.byref(bt)) else None


def status_bytes(
    seq: int,
    st,
    fw_id: int,
    cfg: int,
    tgt: int = 0,
    ack: int = 0,
    qok: int = 0x3F,
    drives_c=None,
    state_c=None,
    *,
    m: MachineDef,
) -> bytes:
    """What the C encoder makes of hwc/motor/linkvocab.py Status `st` (its drives and state in the firmware's own enums; `st.back` is the heartbeat's)."""
    dr = drives_c if drives_c is not None else [DRIVE_C[d] for d in st.drives] or [DRIVE_C["off"]] * m.n
    state = state_c if state_c is not None else wire.STATES.index(st.state)
    out = C.create_string_buffer(wire.MAX_FRAME)
    fault = (st.fault or "").encode()
    n = app.codec(build_of(m.name)).sw_status(
        out,
        seq,
        (C.c_double * m.n)(*st.t),
        (C.c_double * m.n)(*st.q),
        st.now,
        st.off,
        state,
        (C.c_int * m.n)(*dr),
        int(st.clearable),
        int(bool(st.fault)),
        fault,
        fw_id,
        cfg,
        tgt,
        ack,
        qok,
        sum(1 << i for i in st.back or ()),
        st.back is not None,
    )
    return out.raw[:n]


def health_bytes(h, m: MachineDef) -> bytes:
    """What the C encoder (fw_wire_health) makes of hwc/motor/linkvocab.py HealthMsg `h`, a layout with its tail."""
    counts = [
        h.f5_deferred,
        h.f5_clipped,
        h.stray,
        h.bad_crc,
        h.tx_refused,
        *h.asks,
        *h.misses,
        *h.skips,
        *h.slips,
        *h.giveups,
    ]
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = app.codec(build_of(m.name)).sw_health(
        out,
        h.seq,
        (C.c_uint32 * len(counts))(*counts),
        bytes([*h.tec, 0, 0][:2] + [*h.rec, 0, 0][:2]),  # (sim_app.c reads two of each; a one-bus core takes the first)
        h.reset or 0,
        h.up_ms or 0,
        (C.c_int16 * m.n)(*h.turns),
        h.turns_crc or 0,
        (C.c_uint32 * 7)(*(h.aux or (0,) * 7)),
        (C.c_uint32 * 4)(*_fan_fields(h.fan)),
        (C.c_uint32 * 3)(*_mpwr_fields(h.mpwr)),
        *_amb_fields(h.ambiguous, m.n),
        (C.c_uint32 * 4)(*(h.down or (0, 0, 0, 0))),
        (C.c_uint32 * 3)(*(h.quiet or (0, 0, 0))),
        (C.c_uint32 * 3)(*(h.tgt or (0, 0, 0))),
    )
    return out.raw[:n]


def _fan_fields(f) -> tuple:
    return (0, 0, 0, 0) if f is None else (f.level, f.pm, f.duty, int(f.kick))


def _amb_fields(delta, n: int) -> tuple:
    """The ambiguity tail (wire rev 3) as the firmware's fields: the mask (bit i = leg i named) and each Δ in tenths (0 where clear)."""
    if delta is None:
        return 0, (C.c_int16 * n)(*([0] * n))
    mask = sum(1 << i for i, d in enumerate(delta) if d is not None)
    return mask, (C.c_int16 * n)(*(0 if d is None else round(math.degrees(d) * 10) for d in delta))


def _mpwr_fields(s) -> tuple:
    return (0, 0, 0) if s is None else (int(s.on), s.ms, s.dwell_ms)


def fanst_bytes(f) -> bytes:
    """FANST's frame as the firmware encodes it (fw_wire_fanst) from hwc/motor/linkvocab.py FanState `f` (its `seq` the FAN it answers)."""
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_fanst(out, f.seq, (C.c_uint32 * 4)(*_fan_fields(f)))
    return out.raw[:n]


def lightst_bytes(s) -> bytes:
    """LIGHTST's frame as the firmware encodes it (fw_wire_lightst) from hwc/motor/linkvocab.py LightState `s`."""
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_lightst(out, s.seq, s.level)
    return out.raw[:n]


def mpwrst_bytes(s) -> bytes:
    """MPWRST's frame as the firmware encodes it (fw_wire_mpwrst) from hwc/motor/linkvocab.py MpwrState `s` (its `seq` the MPWR it answers)."""
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_mpwrst(out, s.seq, (C.c_uint32 * 3)(*_mpwr_fields(s)))
    return out.raw[:n]


def fdiag_bytes(d) -> bytes:
    """FDIAG's frame as the firmware encodes it (fw_wire_fdiag) from hwc/motor/linkvocab.py FollowDiag `d`, its six registers in the firmware's order."""
    ints = [d.n, d.leg, d.end, d.hold, *(x for r in d.reads for x in (r.code, len(r.data)))]
    reals = [d.t, d.done, d.command, d.read, d.origin, *(x for r in d.reads for x in (r.asked, r.answered))]
    out = C.create_string_buffer(wire.MAX_FRAME)
    data = b"".join(r.data.ljust(6, b"\0") for r in d.reads)
    n = L.sw_fdiag(out, (C.c_int * len(ints))(*ints), (C.c_double * len(reals))(*reals), data)
    return out.raw[:n]


def origin_bytes(seq: int, turns) -> bytes:
    """ORIGIN's frame as the C side frames it (sw_origin, from the layout of fw_wire.h)."""
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_origin(out, seq, (C.c_int16 * N)(*turns))
    return out.raw[:n]


def reply_bytes(seq: int, ok: bool, text: str) -> bytes:
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_reply(out, seq, int(ok), text.encode())
    return out.raw[:n]


def auxline_bytes(seq: int, body: str) -> bytes:
    """AUXLINE's frame as the firmware encodes it (fw_wire_auxline)."""
    out = C.create_string_buffer(wire.MAX_FRAME)
    n = L.sw_auxline(out, seq, body.encode())
    return out.raw[:n]


@dataclass
class Decoded:
    msgs: list
    frames: int
    bad: int


def decode(stream: bytes, cap: int = 4096) -> Decoded:
    arr, fr, bad = (app.msg_type(N) * cap)(), C.c_uint32(), C.c_uint32()
    k = L.sw_decode(stream, len(stream), arr, cap, C.byref(fr), C.byref(bad))
    return Decoded(list(arr[:k]), fr.value, bad.value)
