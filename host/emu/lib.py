"""The G474 firmware core (firmware/g474/core, plain C) as a Python object: built with the system C compiler
(make -C firmware/g474), loaded with ctypes. Flat wrappers over firmware/g474/test/sim_lib.c; the parity
tests (tests/test_g474c_*.py) drive it and the Python model with the same inputs."""

from __future__ import annotations

import ctypes as C
import fcntl
import hashlib
import os
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from core import paths
from hwc.motor.fwcfg import const
from hwc.motor.rate import FIRMWARE_HZ

FW = paths.FW_G474
EXT = "dylib" if sys.platform == "darwin" else "so"


class Out(C.Structure):
    _fields_ = [("bus", C.c_int), ("id", C.c_uint16), ("dlc", C.c_uint8), ("d", C.c_uint8 * 8), ("t", C.c_double)]


def _build(machine: str) -> Path:
    """The core's shared library, built once (pytest workers one at a time). A build flag from the environment (`CFLAGS=-DFW_FLAG_EVERY=5`: the
    firmware's A/B arms, firmware/g474/platformio.ini) builds in a directory of its own, so two arms never share objects."""
    paths.link_hwc_sources()
    flags = os.environ.get("CFLAGS", "")
    sub = f"build/{machine}/cf-{hashlib.md5(flags.encode()).hexdigest()[:8]}" if flags else f"build/{machine}"
    (FW / sub).mkdir(parents=True, exist_ok=True)
    with open(FW / sub / ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = subprocess.run(
            ["make", "-C", str(FW), "-s", f"SP2_BUILD_MACHINE={machine}", f"B={sub}", f"{sub}/libg474sim.{EXT}"],
            capture_output=True,
            text=True,
        )
        if done.returncode:
            raise RuntimeError(f"building the core ({flags!r}): {done.stderr[-1500:]}")
    return FW / sub / f"libg474sim.{EXT}"


@cache
def _load(machine: str) -> C.CDLL:
    lib = C.CDLL(str(_build(machine)))
    dp, vp = C.POINTER(C.c_double), C.c_void_p
    sig = {
        "sl_fw_new": (vp, [dp, C.c_double]),
        "sl_machine": (None, [dp]),
        "sl_fw_set_cal": (None, [vp, dp, dp]),
        "sl_fw_force_state": (None, [vp, C.c_int]),
        "sl_fw_run": (None, [vp, C.c_double]),
        "sl_fw_usb": (None, [vp, C.c_double, dp, C.c_double, C.c_int]),
        "sl_fw_power": (C.c_int, [vp, C.c_double, C.c_int]),
        "sl_fw_reboot": (C.c_int, [vp, C.c_double, C.c_int]),
        "sl_fw_supply": (None, [vp, C.c_double, C.c_int]),
        "sl_fw_can_rx": (None, [vp, C.c_double, C.c_int, C.c_char_p, C.c_int, C.c_double]),
        "sl_fw_tx_done": (None, [vp, C.c_int, C.c_double]),
        "sl_fw_next_wake": (C.c_double, [vp]),
        "sl_fw_err": (C.c_char_p, [vp]),
        "sl_fw_reports": (C.c_int, [vp]),
        "sl_fw_pop": (C.c_int, [vp, C.POINTER(Out)]),
        "sl_fw_status": (None, [vp, C.c_double, dp, C.c_char_p, C.c_int]),
        "sl_fw_get": (C.c_double, [vp, C.c_int, C.c_int]),
        "sl_play_new": (vp, []),
        "sl_play_put": (None, [vp, C.c_double, C.c_double, dp]),
        "sl_play_at": (C.c_double, [vp, C.c_int, C.c_double]),
        "sl_play_reset": (None, [vp]),
        "sl_play_get": (C.c_double, [vp, C.c_int]),
        "sl_tick_new": (vp, [C.c_double]),
        "sl_tick_sample": (None, [vp, C.c_double]),
        "sl_tick_reset": (None, [vp]),
        "sl_tick_confirm": (None, [vp, C.c_double, C.c_double]),
        "sl_tick_known": (None, [vp, C.c_double, C.c_double, C.c_double]),
        "sl_tick_get": (C.c_double, [vp, C.c_int]),
        "sl_tick_fresh": (C.c_int, [vp, C.c_double]),
        "sl_tick_index": (C.c_int64, [vp, C.c_double]),
        "sl_tick_time": (C.c_double, [vp, C.c_int64]),
        "sl_tick_samples": (None, [vp, dp, dp]),
        "sl_f5": (C.c_int, [C.c_int] * 4 + [C.c_char_p]),
        "sl_make": (C.c_int, [C.c_int, C.c_char_p, C.c_int, C.c_char_p]),
        "sl_stall": (C.c_int, [C.c_int] * 4 + [C.c_char_p]),
        "sl_silence": (C.c_int, [C.c_int, C.c_uint, C.c_char_p]),
        "sl_cfg_read": (C.c_int, [C.c_int] * 3 + [C.c_char_p]),
        "sl_quant": (C.c_longlong, [C.c_double]),
    }
    for name, (res, args) in sig.items():
        getattr(lib, name).restype, getattr(lib, name).argtypes = res, args
    return lib


L = _load("stewart")


class Machine(NamedTuple):
    name: str
    n: int
    per_bus: int
    ratio: tuple[float, ...]  # motor turns per output turn, by drive
    rpm: int  # the F5 speed field
    current_ma: int  # a drive's working current


@cache
def machine(name: str = "stewart") -> Machine:
    """A machine of firmware/g474/machines/, read from the core built for it."""
    v = (C.c_double * (2 + 16))()
    _load(name).sl_machine(v)
    n = int(v[0])
    header = FW / "machines" / name / "machine.h"
    rpm, ma = (int(const(k, header)) for k in ("F5_RPM", "CURRENT_MA_DEFAULT"))
    return Machine(name, n, int(v[1]), tuple(v[2 : 2 + n]), rpm, ma)


def _d(a) -> C.Array:
    return (C.c_double * len(a))(*[float(x) for x in a])


def _frame(fn, *args) -> tuple[int, bytes]:
    buf = C.create_string_buffer(8)
    n = fn(*args, buf)
    return n, buf.raw[:n]


def f5(i: int, rpm: int, acc: int, counts: int) -> bytes:
    return _frame(L.sl_f5, i, rpm, acc, counts)[1]


def make(i: int, payload: bytes) -> bytes:
    buf = C.create_string_buffer(8)
    n = L.sl_make(i, payload, len(payload), buf)
    return buf.raw[:n]


def stall(i: int, on: bool, time_units: int, err: int) -> bytes:
    return _frame(L.sl_stall, i, int(on), time_units, err)[1]


def silence(i: int, ms: int) -> bytes:
    return _frame(L.sl_silence, i, ms)[1]


def cfg_read(i: int, code: int, sub: int = -1) -> bytes:
    return _frame(L.sl_cfg_read, i, code, sub)[1]


def quant(x: float) -> int:
    return int(L.sl_quant(x))


class Play:
    """firmware/g474/core/fw_play.c: the playout."""

    def __init__(self):
        self.h = L.sl_play_new()

    def put(self, local: float, tag: float, q) -> None:
        L.sl_play_put(self.h, local, tag, _d(q))

    def at(self, i: int, local: float) -> float:
        return L.sl_play_at(self.h, i, local)

    def reset(self) -> None:
        L.sl_play_reset(self.h)

    off = property(lambda s: L.sl_play_get(s.h, 0))
    seen = property(lambda s: L.sl_play_get(s.h, 1))
    count = property(lambda s: int(L.sl_play_get(s.h, 2)))


class TickC:
    """fw_tick.c: one drive's tick fit (tests/test_tickfit.py holds it to a direct least squares)."""

    def __init__(self, nominal: float):
        self.h = L.sl_tick_new(nominal)

    def sample(self, x: float) -> None:
        L.sl_tick_sample(self.h, x)

    def reset(self) -> None:
        L.sl_tick_reset(self.h)

    def confirm(self, lo: float, hi: float) -> None:
        L.sl_tick_confirm(self.h, lo, hi)

    def known(self, tick: float, period: float, local: float) -> None:
        L.sl_tick_known(self.h, tick, period, local)

    def fresh(self, local: float) -> bool:
        return bool(L.sl_tick_fresh(self.h, local))

    def index(self, local: float) -> int:
        return int(L.sl_tick_index(self.h, local))

    def time(self, k: int) -> float:
        return L.sl_tick_time(self.h, k)

    def samples(self) -> tuple[list, list]:
        n, x = (C.c_double * 128)(), (C.c_double * 128)()
        L.sl_tick_samples(self.h, n, x)
        m = int(L.sl_tick_get(self.h, 5))
        return list(n)[:m], list(x)[:m]

    phase = property(lambda s: L.sl_tick_get(s.h, 0))
    period = property(lambda s: L.sl_tick_get(s.h, 1))
    last = property(lambda s: L.sl_tick_get(s.h, 2))
    good = property(lambda s: int(L.sl_tick_get(s.h, 3)))
    locked = property(lambda s: bool(L.sl_tick_get(s.h, 4)))
    n = property(lambda s: s.samples()[0])
    x = property(lambda s: s.samples()[1])


class FwC:
    """The whole core: fw_t over flat calls; the frames it sends are drained with `pop()`."""

    fifo = 0  # no bounded TX FIFO (host/emu/applib.py AppC has one): unbounded, no TX completion reported

    def set_ec(self, bus: int, tec: int, rec: int) -> None:
        raise NotImplementedError("the bare core reads no error counters (fifo 0: World never calls this)")

    def tx_cancel(self, now: float, bus: int, frames: list[tuple[int, bytes]]) -> None:
        raise NotImplementedError("the bare core queues no frame (fifo 0: World never calls this)")

    def __init__(
        self,
        now: float,
        ratio=None,  # (None: the machine's, as rpm)
        rpm=None,
        acc=0,
        read_hz=100.0,
        pattern=3,
        tim=(1 / FIRMWARE_HZ, 0.0),
        isr_margin=1e-4,
        sign=None,
        f5n=0,
        machine_name="stewart",
    ):
        self.machine = machine(machine_name)
        self.L = _load(machine_name)
        sign = (1.0,) * self.machine.n if sign is None else sign
        c = _d([ratio or 0, rpm or 0, acc, read_hz, pattern, tim[0], tim[1], isr_margin, *sign, f5n])
        self.h = self.L.sl_fw_new(c, now)

    def tx_done(self, bus: int, t_end: float) -> None:
        self.L.sl_fw_tx_done(self.h, bus, t_end)

    def set_cal(self, abs_zero, land) -> None:
        self.L.sl_fw_set_cal(self.h, _d(abs_zero), _d(land))

    def force_state(self, state: int) -> None:
        """Tests only: put the core in `state` (fw_state) and nothing else (what a command meets there)."""
        self.L.sl_fw_force_state(self.h, state)

    def run(self, t: float) -> None:
        self.L.sl_fw_run(self.h, t)

    def usb(self, t: float, q, tag: float, tagged: bool = True) -> None:
        self.L.sl_fw_usb(self.h, t, _d(q), tag, int(tagged))

    def power(self, t: float, action: int) -> bool:
        return bool(self.L.sl_fw_power(self.h, t, action))

    def reboot(self, t: float, leg: int) -> bool:
        return bool(self.L.sl_fw_reboot(self.h, t, leg))

    def supply(self, t: float, on: bool) -> None:
        """The motor supply as the core is told it (fw_supply): the bare core has no switch of its own."""
        self.L.sl_fw_supply(self.h, t, int(on))

    def can_rx(self, t: float, leg: int, data: bytes, t_end: float) -> None:
        self.L.sl_fw_can_rx(self.h, t, leg, data, len(data), t_end)

    def pop(self) -> list[tuple[int, int, bytes, float]]:
        out, o = [], Out()
        while self.L.sl_fw_pop(self.h, o):
            out.append((o.bus, o.id, bytes(o.d[: o.dlc]), o.t))
        return out

    def status(self, now: float) -> dict:
        v, fault = (C.c_double * 26)(), C.create_string_buffer(256)
        self.L.sl_fw_status(self.h, now, v, fault, 256)
        n = self.machine.n
        return {
            "t": np.array(v[0:n]),
            "q": np.array(v[6 : 6 + n]),
            "now": v[12],
            "off": v[13],
            "state": int(v[14]),
            "clearable": bool(v[15]),
            "drives": [int(x) for x in v[16 : 16 + n]],
            "has_fault": bool(v[22]),
            "fault": fault.value.decode(),
        }

    def get(self, what: int, i: int = 0) -> float:
        return self.L.sl_fw_get(self.h, what, i)

    err = property(lambda s: s.L.sl_fw_err(s.h).decode())
    reports = property(lambda s: s.L.sl_fw_reports(s.h))
    next_wake = property(lambda s: s.L.sl_fw_next_wake(s.h))
