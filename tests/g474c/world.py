"""Two machines that must behave alike: the Python G474 (host/firmware.py, the spec) and the C core
(firmware/g474/core, through tests/g474c/lib.py), each over its own copy of the same six SERVO42D
models (balance/drive.py Drive, clocked) on balance/can.py buses, with a crude shaft under each drive
(a unit inertia: the plant's mechanics are not what is compared). Same host frames, same power commands,
same faults injected; what the drives are sent and what the firmware holds are compared step by step.

The drives' reads are whole encoder counts (the sim does not quantize them; the real 0x31/0x35 do, and
the C core can only see counts), in both worlds."""

from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace

import numpy as np

from balance.can import buses
from balance.drive import Drive
from balance.servo import MACHINE_VDC, load, with_vdc
from host.firmware import G474, Calibration
from tests.g474c import lib as c

N = 6
Q = 16384 / (2 * math.pi)  # absAxis counts per motor rad
DT = None


def qz(x: float) -> float:
    return math.floor(x * Q + 0.5) / Q


class LoggedDrive(Drive):
    """A Drive that notes every command it is sent (arrival time, leg, what) and can go mute."""

    def __init__(self, leg: int, log: list, *a, **k):
        super().__init__(*a, **k)
        self.leg, self.log, self.mute = leg, log, False

    def read_pos(self) -> float:
        return qz(super().read_pos())

    def read_abs(self) -> float:
        return (math.floor(super().read_abs() * Q + 0.5) % 16384) / Q

    def f5(self, t, target, speed_rpm, acc):
        self.log.append((t, self.leg, "f5", target, speed_rpm, acc))
        super().f5(t, target, speed_rpm, acc)

    def f3(self, t, on):
        self.log.append((t, self.leg, "f3", on))
        super().f3(t, on)

    def f7(self, t):
        self.log.append((t, self.leg, "f7"))
        super().f7(t)

    def zero(self, t):
        self.log.append((t, self.leg, "zero"))
        super().zero(t)

    def clear(self, t):
        self.log.append((t, self.leg, "clear"))
        super().clear(t)

    def request(self, t, fn):
        self.log.append((t, self.leg, "request"))
        if not self.mute:
            super().request(t, fn)

    def set_stall(self, t, err, time, fn=None):
        self.log.append((t, self.leg, "set_stall", err, time))
        if not self.mute:
            super().set_stall(t, err, time, fn)

    def set_silence(self, t, silence, fn=None):
        self.log.append((t, self.leg, "set_silence", silence))
        if not self.mute:
            super().set_silence(t, silence, fn)


class Plant:
    """Just enough plant for host.firmware.G474: n, ratio, drives, t, s, the step. Each shaft: a unit
    inertia driven by the drive's acceleration command, held by stops (a jammed leg)."""

    def __init__(self, abs0, clocks, theta0, log):
        p, fixed = load()
        self.servo_p = with_vdc(p, fixed, MACHINE_VDC)
        self.dt = self.servo_p["dt"]
        self.n, self.ratio, self.s = N, 16.0, 0
        self.q0 = np.zeros(N)
        self.m = SimpleNamespace(opt=SimpleNamespace(timestep=self.dt))
        self.drives = [LoggedDrive(i, log, self.servo_p, None, float(abs0[i]), clocks[i]) for i in range(N)]
        self.theta, self.omega = np.array(theta0, float), np.zeros(N)
        self.lo, self.hi = np.full(N, -np.inf), np.full(N, np.inf)  # stops: a jammed shaft has both on itself

    @property
    def t(self) -> float:
        return self.s * self.dt

    def step(self) -> None:
        t = self.t
        for i, dv in enumerate(self.drives):
            a = dv.step(t, self.theta[i], self.omega[i])
            self.omega[i] += a * self.dt
            self.theta[i] += self.omega[i] * self.dt
            if not self.lo[i] <= self.theta[i] <= self.hi[i]:  # a stop: the shaft stays on it
                self.theta[i], self.omega[i] = min(max(self.theta[i], self.lo[i]), self.hi[i]), 0.0
        self.s += 1


def cal_and_start(clocks, rng):
    """(abs0, calibration, theta0): the magnets' angles, what the factory measured (landing within the
    window), the shafts' start (lying at their landing)."""
    abs0 = np.linspace(0.3, 5.9, N)
    land_true = rng.uniform(-0.08, -0.02, N)
    cal = Calibration(abs0, land_true + rng.uniform(-0.08, 0.08, N))
    return abs0, cal, 16.0 * land_true


class PyWorld:
    name = "py"

    def __init__(self, abs0, cal, theta0, clocks, **delivery):
        self.log: list = []
        self.p = Plant(abs0, clocks, theta0, self.log)
        self.fw = G474(self.p, cal, 3000, 0, 100.0, **delivery)
        self.wlog: list = []
        tap(self.fw.bus, self.wlog)

    def usb(self, q, tag):
        self.fw.usb(q, tag)

    def power(self, action: str):
        try:
            self.fw.power(action)
            return ""
        except ValueError as e:
            return str(e)

    def step(self):
        self.fw.pre_step()
        self.p.step()
        self.fw.post_step()

    def snap(self) -> dict:
        fw = self.fw
        return {"state": fw.state, "fault": fw.fault or "", "drives": list(fw.drives), "c": fw.c.copy(), "q": fw.q.copy(),
                "t_read": fw.t_read.copy(), "target": fw._target.copy(), "slot_t": fw.slot_t.copy(),
                "send_at": fw.send_at.copy(), "slot_k": fw.slot_k.copy(), "skips": fw.skips.copy(),
                "asks": fw.asks.copy(), "epoch": fw.epoch.copy(), "misses": fw.misses.copy(), "tim_k": fw.tim_k,
                "locked": [t.locked for t in fw.ticks], "period": [t.period for t in fw.ticks],
                "phase": [t.phase for t in fw.ticks], "booted": len(fw.booted), "enabled": fw.enabled.copy(),
                "tripped": fw.tripped.copy(), "usb_t": fw.usb_t}


class CWorld:
    name = "c"

    def __init__(self, abs0, cal, theta0, clocks, fw=None, addr=None):
        """fw: the firmware object (default: the bare core; tests/g474c/appworld.py gives the whole app over USB bytes);
        addr: each leg's drive address (default leg + 1): the bus is (address - 1) // 3."""
        self.log: list = []
        self.p = Plant(abs0, clocks, theta0, self.log)
        self.buses = buses()
        self.wlog: list = []
        tap(self.buses, self.wlog)
        self.addr = list(addr) if addr else list(range(1, N + 1))
        self.sent: list = []  # (bus, address, command byte) of every frame the firmware sent
        self.fw = fw or c.FwC(0.0)
        if cal is not None:
            self.fw.set_cal(cal.abs_zero, cal.land)
        self.now = 0.0

    # ---- the buses: what the firmware sent reaches the drive; what it answers goes back ----
    def _emit(self) -> None:
        for bus, ident, data, t in self.fw.pop():
            self.sent.append((bus, ident, data[0]))
            leg = self.addr.index(ident)
            self.buses[bus].send(t, len(data), self._arrive(leg, data))

    def _reply(self, leg: int, payload: bytes | Callable[[], bytes]):
        bus = self.buses[(self.addr[leg] - 1) // 3]

        def served(ts):
            body = payload() if callable(payload) else payload
            frame = c.make(self.addr[leg], body)
            end = bus.send(ts, len(frame), lambda tr: self.fw.can_rx(self.now, leg, frame, tr))
            self.fw.bus_busy((self.addr[leg] - 1) // 3, end)  # the Python bus knows a reply from the moment the drive sends it
        return served

    def _arrive(self, leg: int, d: bytes):
        dv = self.p.drives[leg]
        code = d[0]

        def counts(x: float) -> bytes:
            return (round(x * Q) & 0xFFFFFFFFFFFF).to_bytes(6, "big")

        def fn(ta: float) -> None:
            if code == 0xF5:
                n = int.from_bytes(d[4:7], "big", signed=True)
                dv.f5(ta, n / Q, (d[1] << 8) | d[2], d[3])
            elif code == 0xF3:
                dv.f3(ta, bool(d[1]))
            elif code == 0xF7:
                dv.f7(ta)
            elif code == 0x92:
                dv.zero(ta)
            elif code == 0x3D:
                dv.clear(ta)
            elif code == 0x31:
                dv.request(ta, self._reply(leg, lambda: bytes([0x31]) + counts(dv.read_pos())))
            elif code == 0x35:
                dv.request(ta, self._reply(leg, lambda: bytes([0x35]) + counts(dv.read_abs())))
            elif code == 0x39:  # the position error, 51200 per turn of the motor (frozen while tripped: Drive.read_err)
                dv.request(ta, self._reply(leg, lambda: bytes([0x39]) + round(dv.read_err() / (2 * math.pi) * 51200).to_bytes(4, "big", signed=True)))
            elif code == 0x32:  # the speed, RPM of the motor
                dv.request(ta, self._reply(leg, lambda: bytes([0x32]) + round(dv.omega * 60 / (2 * math.pi)).to_bytes(2, "big", signed=True)))
            elif code in (0x3A, 0x3E):
                dv.request(ta, self._reply(leg, lambda: bytes([code, int(dv.enabled if code == 0x3A else dv.tripped)])))
            elif code == 0x00 and d[1] == 0x9D:
                def cfg():
                    err, tm = dv.stall_config()
                    units, cnt = round(tm / 0.0202), round(math.degrees(err) * 100)
                    return bytes([0x9D, int(err > 0), units >> 8, units & 255, cnt >> 8, cnt & 255])
                dv.request(ta, self._reply(leg, cfg))
            elif code == 0x9D:
                units, cnt = (d[2] << 8) | d[3], (d[4] << 8) | d[5]
                dv.set_stall(ta, math.radians(cnt / 100), 0.202 if units == 10 else units * 0.0202,
                             self._reply(leg, bytes([0x9D, 1])))
            elif code == 0x98:
                ms = int.from_bytes(d[1:5], "big")
                dv.set_silence(ta, 0.3026 if ms == 300 else ms / 1e3, self._reply(leg, bytes([0x98, 1])))
            else:
                raise AssertionError(f"a frame the model has no drive for: {d.hex()}")
        return fn

    def usb(self, q, tag):
        self.fw.usb(self.p.t, q, tag)
        self._emit()

    def power(self, action: str):
        ok = self.fw.power(self.p.t, ["enable", "release", "stop", "clear"].index(action))
        self._emit()
        return "" if ok else self.fw.err

    def step(self):
        t = self.now = self.p.t
        for b in self.buses:
            if t >= b.next:
                b.step(t)
        self.fw.run(t)
        self._emit()
        self.p.step()

    def snap(self) -> dict:
        fw, g = self.fw, self.fw.get
        st = fw.status(self.p.t)
        rng = range(N)
        return {"state": ["booting", "off", "enabling", "on", "stopped", "fault", "clearing"][st["state"]],
                "fault": st["fault"] if st["has_fault"] else "", "drives": [["off", "on", "tripped", "clearing"][d] for d in st["drives"]],
                "c": np.array([g(5, i) for i in rng]), "q": np.array([g(2, i) for i in rng]),
                "t_read": np.array([g(4, i) for i in rng]), "target": np.array([g(6, i) for i in rng]),
                "slot_t": np.array([g(0, i) for i in rng]), "send_at": np.array([g(1, i) for i in rng]),
                "slot_k": np.array([g(12, i) for i in rng]), "skips": np.array([g(13, i) for i in rng]),
                "asks": np.array([g(16, i) for i in rng]), "epoch": np.array([g(17, i) for i in rng]),
                "misses": np.array([g(18, i) for i in rng]), "tim_k": int(g(101)),
                "locked": [bool(g(11, i)) for i in rng], "period": [g(9, i) for i in rng],
                "phase": [g(8, i) for i in rng], "booted": bin(int(g(103))).count("1"),
                "enabled": np.array([bool(g(21, i)) for i in rng]), "tripped": np.array([bool(g(22, i)) for i in rng]),
                "usb_t": g(102)}


def tap(buses_, wlog: list) -> None:
    """Note every frame put on a bus: (time sent, bus, data bytes)."""
    for k, b in enumerate(buses_):
        send = b.send

        def noting(t, nbytes, fn, send=send, k=k):
            wlog.append((t, k, nbytes))
            return send(t, nbytes, fn)
        b.send = noting
