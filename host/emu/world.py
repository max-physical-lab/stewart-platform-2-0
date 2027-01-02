"""The C firmware (core + USB codec, host/emu/lib.py, applib.py) over a machine's SERVO42D models on its CAN buses (hwc/motor/emu/can.py): the
one simulated controller. What it sits on is an adapter (host/emu/plants.py: a crude unit-inertia shaft under each drive, or a MuJoCo
machine); what a drive does wrong is another (hwc/motor/emu/drivelink.py: mute, frozen, trip, lose_enable, set by `fault`). Each drive
also keeps its settings page (FACTORY below: the config reads and writes the boot provisions from, controller-g474 §6 step 2), and in
the factory's ack mode says a command is done with frames nobody asked for after each F5 (servo42d-model §1).

A frame the firmware sends reaches its drive when its last bit is on the wire (`at_drive` is the drive's side: the commands the
model answers, including a follow fault's diagnosis reads); what the drive answers goes back over the same wire. `step`
is one plant step (buses due, the firmware, the plant); `advance(t)` is the same steps with the idle ones left to the plant's own
kernel (nothing due on a bus, no firmware wake: the firmware is event-driven, host/emu/lib.py `next_wake`)."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Protocol, runtime_checkable

import numpy as np

from hwc.motor.emu.can import buses

from . import lib as c
from hwc.motor.linkvocab import ACTIONS, POWER_STATES
from hwc.motor.emu.drivelink import Q, DriveLink, Supply
from .plants import CrudePlant, Plant
from hwc.motor.emu.record import Record, record

FAULTS = ("mute", "frozen_f5")  # the attributes of DriveLink; `trip` and `lose_enable` are acts
# The SERVO42D hard-stops 2.6 ms after the heartbeat it is set to (measured: 0x98 at 300 ms stops it at 302.6 ms,
# docs/hardware/servo42d/09-protection.md); the model stops a drive at the set time plus this. 0 turns the heartbeat off, no offset.
DRIVE_SILENCE_OFFSET_S = 0.0026
# A SERVO42D's power-up, s from its supply coming on (each drive draws its own from these ranges). Measured on the bench 2026-12-11 (four power-ups of
# the six drives through the G474's switch: the 800 Hz STATUS and the console's U lines, docs/hardware/controller-g474.md, the motor supply): it
# acknowledges and answers from UP_ANSWER (0x3A = 0), says enabled from UP_ENABLE, and its power-up ends UP_GAP after that. Until that end its 0x31 is its raw
# single-turn angle and a 0x92 is not taken; at the end it loads its power-up state over whatever it was sent: its count 0 where the shaft stands, enabled.
UP_ANSWER = (0.79, 0.81)
UP_ENABLE = (1.015, 1.035)
UP_GAP = (
    1.44,
    1.46,
)  # s from "says enabled" to the power-up's end, drawn from the time it says enabled (bench 12-11: 1.46 s at most; #522)
UP_END_RANGE = (
    UP_ENABLE[0] + UP_GAP[0],
    UP_ENABLE[1] + UP_GAP[1],
)  # s from the supply: the span in which a power-up ends (what a test waits past)
# by machine: UP_ANSWER, UP_ENABLE, UP_GAP. The gimbal's, measured on the real machine 2027-01-02: silent until 0.90 s after its
# supply, 0x3A first says 1 at 1.07 s, the power-up ends at 2.75-2.76 s.
UP = {"stewart": (UP_ANSWER, UP_ENABLE, UP_GAP), "gimbal": ((0.89, 0.91), (1.06, 1.08), (1.68, 1.69))}
UP_SEED = 0x5057  # (their draws are their own stream: the reply lateness's draws do not move)
# A frame nobody acknowledges (no drive on its bus has its supply: the first 0.79 s after the switch goes on, #522) is retransmitted by the
# controller and holds the FIFO behind it; the port cancels a FIFO stuck this long (firmware/g474/machines/stewart/board.h BOARD_TX_STUCK_S, hal_can_irq.c).
TX_STUCK_S = 0.020
TEC_PASSIVE = (
    128  # an unacknowledged transmitter's error counter stops here: error-passive, never bus-off (ISO 11898-1)
)


def _counts(x: float) -> bytes:
    return (round(x * Q) & 0xFFFFFFFFFFFF).to_bytes(6, "big")


# What a drive's read answers after its code, read when it serves the request.
READS: dict[int, Callable[[DriveLink], bytes]] = {
    0x31: lambda dv: _counts(dv.read_pos()),
    0x35: lambda dv: _counts(dv.read_abs()),
    # the position error, 51200 per motor turn (frozen while tripped: Drive.read_err)
    0x39: lambda dv: round(dv.read_err() / (2 * math.pi) * 51200).to_bytes(4, "big", signed=True),
    0x32: lambda dv: round(dv.omega * 60 / (2 * math.pi)).to_bytes(2, "big", signed=True),  # RPM of the motor
    0x34: lambda dv: bytes([0]),  # the IO port byte: no input wired in the sim
    0x3A: lambda dv: bytes([int(dv.enabled)]),
    0x3E: lambda dv: bytes([int(dv.tripped)]),
}

# A fresh drive's settings page at the manual's defaults (docs/hardware/servo42d): 0x8C 01 01 ack+completion
# (04-config-commands.md:103); 0x82 02 CR_vFOC (04:19); 0x96 Kp220/Ki100 (07-pid-tuning.md:19-20) and
# Kd270/Kv320 (07:26-27); 0x95 enable 1, threshold 200 (04:121-122); 0x4A 00 sync off (11-multi-motor-sync.md:38).
# 0x9B 04 = 50 % holding (04 "Set Holding Current %"); 0x84 16 subdivisions (no default in the vendored manual; 05:10 takes
# the speed word as rpm at 16/32/64). 0x83 has no manual default (04:26-27 gives only the range, to 3000 mA): 3000 is the flash value
# firmware/g474/machines/stewart/machine.h FW_CURRENT_MA_DEFAULT states. The boot (fw_boot.c CFG) overwrites each of these
# except where a manual default already is the provisioned value: 0x95, 0x4A, and 0x83 at the default current; the Stewart writes neither
# 0x84 nor 0x9B (machine.h FW_SUBDIV 0).
FACTORY = {  # (code, sub) -> the bytes its read answers after the code, as the factory ships the drives
    (0x8C, None): b"\x01\x01",
    (0x82, None): b"\x02",
    (0x83, None): b"\x0b\xb8",
    (0x84, None): b"\x10",
    (0x9B, None): b"\x04",
    (0x96, 0): b"\x00\xdc\x00\x64",
    (0x96, 1): b"\x01\x0e\x01\x40",
    (0x95, None): b"\x01\x00\xc8",
    (0x4A, None): b"\x00",
}
WRITES = {
    0x8C: (1, 3),
    0x82: (1, 2),
    0x83: (1, 3),
    0x84: (1, 2),
    0x9B: (1, 2),
    0x95: (1, 4),
    0x4A: (1, 2),
    0x96: (2, 6),
}  # code: the bytes of the frame that are the value
SETTINGS = (*WRITES, 0x01)  # every code a settings write answers (the 0x01 auto-report off included)


@runtime_checkable
class SupplyPin(Protocol):
    """A firmware with the motor supply's pin: the whole app (host/emu/applib.py); the bare core (c.FwC) has none."""

    def motor_on(self) -> bool: ...


class World:
    name = "c"

    def __init__(
        self,
        abs0,
        cal,
        theta0,
        clocks,
        fw,
        addr=None,
        believed=None,
        plant: Callable[[Record], Plant] | None = None,
        log: Record | None = None,
        jitter: tuple[float, float] | None = None,
        seed: int = 0,
        keep: int | None = None,
        refuse=(),
        regs=None,
    ):
        """fw: the firmware object, always the caller's (the whole app, host/emu/applib.py; the bare core c.FwC is the tests' reference);
        addr: each leg's drive address (default leg + 1): the bus is (address - 1) // 3; plant: its adapter, built on the
        world's drive log (`log`: one the caller already gave the plant; default: the crude shaft). believed: the legmap the firmware's CONFIG
        holds (the ID it takes each leg to be; default: addr, a correctly wired machine). jitter: (sigma s, tail share) of a drive's reply
        time past its tick (None: none, the parity worlds'); see `_late`. keep: the newest entries each record keeps (hwc/motor/emu/record.py;
        None: every one). refuse: {(leg, code)}: that drive answers the write of that code with status 0. regs: per leg, the settings
        registers a drive starts from (default: FACTORY, as shipped; a caller may give one a previous boot wrote, shared across worlds)."""
        self.log: Record = record(keep) if log is None else log
        self.m: c.Machine = getattr(fw, "machine", None) or c.machine()
        self.p = plant(self.log) if plant else CrudePlant(abs0, clocks, theta0, self.log, ratio=np.array(self.m.ratio))
        k = self.m.per_bus
        self.buses = buses(tuple(tuple(range(i, i + k)) for i in range(0, self.m.n, k)))
        self.wlog: Record = record(keep)
        tap(self.buses, self.wlog)
        self.addr = list(addr) if addr else list(range(1, self.m.n + 1))
        self.believed = list(believed) if believed else list(self.addr)
        self.asked: np.ndarray | None = None  # the last frame a caller's stream sent (rad by drive)
        self.sent: Record = record(keep)  # (bus, address, command byte) of every frame the firmware sent
        self.fw = fw
        if cal is not None:
            self.fw.set_cal(cal.abs_zero, cal.land)
        self.now = 0.0
        self.stuck: list[list[tuple[int, bytes]]] = [
            [] for _ in self.buses
        ]  # per bus: (id, data) of the frames no drive has acknowledged
        self.stuck_since = [math.inf] * len(self.buses)
        self.tec = [0] * len(self.buses)  # the transmit error counter the port reports (the G474's ECR)
        self.jitter, self.rng = jitter, np.random.default_rng(seed)
        self._up, self._supply = (
            np.random.default_rng([UP_SEED, seed]),
            0,
        )  # the drives' power-up times (motor), and which switching they belong to
        self._pin = (
            self._pin_now()
        )  # the motor supply's pin as the firmware last drove it (None: a firmware with no pin, the bare core)
        self.refuse = set(refuse)
        self.regs = regs if regs is not None else [dict(FACTORY) for _ in range(self.m.n)]
        self.unsolicited = [0] * self.m.n  # frames a drive sent that no request of the firmware asked for
        self.writes = [0] * self.m.n  # settings written, by leg

    # ---- the buses: what the firmware sent reaches the drive; what it answers goes back ----
    def emit(self) -> None:
        for bus, ident, data, t in self.fw.pop():
            self.sent.append((bus, ident, data[0]))
            self._send(bus, ident, data, t)
        if (
            (pin := self._pin_now()) != self._pin
        ):  # the gate follows the pin: an MPWR the firmware took, or its reset (the pin's boot level is OFF)
            self._pin = pin
            self.motor(bool(pin))

    def _pin_now(self) -> bool | None:
        return self.fw.motor_on() if isinstance(self.fw, SupplyPin) else None

    def _send(self, bus: int, ident: int, data: bytes, t: float) -> None:
        arrive = self.at_drive(self.addr.index(ident), data)
        if self.fw.fifo:  # a bounded TX FIFO: its frame leaves it when the last bit is on the wire and acknowledged (the port reports it)
            arrive = self._on_wire(bus, ident, data, arrive)
        self.buses[bus].send(t, ident, data, arrive)

    def _acked(self, bus: int) -> bool:
        """A drive on `bus` has its supply: its controller acknowledges every frame, whoever it is addressed to."""
        return any(
            self.p.drives[leg].supply is not Supply.DARK
            for leg in range(self.m.n)
            if (self.addr[leg] - 1) // self.m.per_bus == bus
        )

    def _set_tec(self, bus: int, tec: int) -> None:
        self.tec[bus] = tec
        self.fw.set_ec(bus, tec, 0)

    def _on_wire(self, bus: int, ident: int, data: bytes, arrive: Callable[[float], None]) -> Callable[[float], None]:
        def done(ta: float) -> None:
            if self.stuck[bus] or not self._acked(bus):
                if not self.stuck[bus]:
                    self.stuck_since[bus] = ta
                    self._set_tec(bus, TEC_PASSIVE)
                self.stuck[bus].append(
                    (ident, data)
                )  # (retransmitted until acknowledged; the ones behind it wait: _retransmit)
                return
            self.fw.tx_done(bus, ta)
            if self.tec[bus]:
                self._set_tec(bus, self.tec[bus] - 1)
            arrive(ta)

        return done

    def _retransmit(self) -> None:
        """The frames nobody acknowledged: on the wire again once a drive on their bus has its supply, or cancelled by the port after TX_STUCK_S."""
        for bus, held in enumerate(self.stuck):
            if not held:
                continue
            if self._acked(bus):
                self.stuck[bus] = []
                for ident, data in held:
                    self._send(bus, ident, data, self.now)
            elif self.now - self.stuck_since[bus] >= TX_STUCK_S:
                self.stuck[bus] = []
                self.fw.tx_cancel(self.now, bus, held)
                self.emit()  # (an F7 lost this way goes again)

    def _late(self) -> float:
        """How late a drive's reply reaches the wire past its tick (docs/hardware/controller-g474.md §6, the tick fit's error histogram on the board:
        half under 20 us, a quarter 20-50, 1-2 % beyond 200 us): a half-normal of sigma `jitter[0]`, and with probability `jitter[1]` 0.2-1 ms.
        Without it the core's tick fit is always locked and its frames always meet an idle wire, which the board's never are."""
        if self.jitter is None:
            return 0.0
        sigma, tail = self.jitter
        return float(self.rng.uniform(2e-4, 1e-3) if self.rng.random() < tail else abs(self.rng.normal(0.0, sigma)))

    def reply(self, leg: int, payload: bytes | Callable[[], bytes]):
        bus = self.buses[(self.addr[leg] - 1) // self.m.per_bus]

        def served(ts):
            body = payload() if callable(payload) else payload
            frame = c.make(self.addr[leg], body)
            # the firmware takes a reply as the leg its CONFIG says that drive ID is (`believed`): a swapped `addr` under a CONFIG that still
            # says identity makes the reply name the wrong leg, as the bench's would
            bus.send(
                ts + self._late(),
                self.addr[leg],
                frame,
                lambda tr: self.fw.can_rx(self.now, self.believed.index(self.addr[leg]), frame, tr),
            )
            # (no bus_busy here: the board learns of a reply only at its last bit, in can_rx; the wire's busy mark is the core's to set)

        return served

    def at_drive(self, leg: int, d: bytes):
        dv = self.p.drives[leg]
        code = d[0]

        def fn(ta: float) -> None:
            if code == 0xF5:
                self._f5(leg, dv, d, ta)
            elif code == 0xF3:
                dv.f3(ta, bool(d[1]))
            elif code == 0xF7:
                dv.f7(ta)
            elif code == 0x92:
                dv.zero(ta)
            elif code == 0x3D:
                dv.clear(ta)
            elif code in READS:
                dv.request(ta, self.reply(leg, lambda: bytes([code]) + READS[code](dv)))
            elif code == 0x40:
                dv.request(ta, self.reply(leg, b"\x40\x12\x01\x00\x09"))  # a real drive's: 40 12 01 00 09 + crc
            elif code == 0x00:
                self._config_read(leg, dv, d, ta)
            elif code in SETTINGS:
                self._setting_write(leg, dv, d, ta)
            elif code == 0x9D:
                units, cnt = (d[2] << 8) | d[3], (d[4] << 8) | d[5]
                dv.set_stall(
                    ta,
                    math.radians(cnt / 100),
                    0.202 if units == 10 else units * 0.0202,
                    self.reply(leg, bytes([0x9D, 1])),
                )
            elif code == 0x98:
                ms = int.from_bytes(d[1:5], "big")
                dv.set_silence(
                    ta, (ms / 1e3 + DRIVE_SILENCE_OFFSET_S) if ms else 0.0, self.reply(leg, bytes([0x98, 1]))
                )
            else:
                raise AssertionError(f"a frame the model has no drive for: {d.hex()}")

        return fn

    def _f5(self, leg: int, dv: DriveLink, d: bytes, ta: float) -> None:
        n = int.from_bytes(d[4:7], "big", signed=True)
        dv.f5(ta, n / Q, (d[1] << 8) | d[2], d[3])
        if dv.takes("f5"):  # frames nobody asked for: 0x8C XX gates the start frame, YY the completion (04:99-109)
            xx, yy = self.regs[leg][(0x8C, None)]
            if xx:
                self.unsolicited[leg] += 1
                self.reply(leg, b"\xf5\x01")(ta + 2e-4)
                if yy:
                    self.unsolicited[leg] += 1
                    self.reply(leg, b"\xf5\x02")(ta + 5e-3)

    def _config_read(self, leg: int, dv: DriveLink, d: bytes, ta: float) -> None:
        """A 0x00 read: the stall config (0x9D, the drive's own), a follow fault's diagnosis end-limit read (0x90:
        unsupported, FF FF, fw_boot.c), else the settings register the code names (0x96 by sub-index)."""
        if d[1] == 0x9D:

            def cfg():
                err, tm = dv.stall_config()
                units, cnt = round(tm / 0.0202), round(math.degrees(err) * 100)
                return bytes([0x9D, int(err > 0), units >> 8, units & 255, cnt >> 8, cnt & 255])

            dv.request(ta, self.reply(leg, cfg))
        elif d[1] == 0x90:
            dv.request(ta, self.reply(leg, b"\x90\xff\xff"))
        else:
            key = (d[1], d[2] if d[1] == 0x96 else None)
            val = self.regs[leg].get(key, b"\xff\xff")  # (an unsupported read answers FF FF)
            dv.request(ta, self.reply(leg, bytes([d[1]]) + val))

    def _setting_write(self, leg: int, dv: DriveLink, d: bytes, ta: float) -> None:
        """A settings write (WRITES, or the 0x01 auto-report off): kept only where the supply state takes it
        (drivelink.py TAKES); the answer is the refusal status a `refuse`d code gets, 2 for 0x83 kept nowhere."""
        code = d[0]
        ok = (leg, code) not in self.refuse
        if code == 0x01:
            dv.request(ta, self.reply(leg, bytes([0x01, d[1], int(ok)])))
        else:
            if ok and dv.takes("setting"):
                a, b = WRITES[code]
                self.regs[leg][(code, d[1] if code == 0x96 else None)] = bytes(d[a:b])
                self.writes[leg] += 1
            dv.request(ta, self.reply(leg, bytes([code, 2 if code == 0x83 and ok else int(ok)])))

    def fault(self, leg: int, kind: str, on: bool = True, k: int = 0) -> None:
        """Give drive `leg` a fault (hwc/motor/emu/drivelink.py): `mute`, `frozen_f5` (attributes: `on`), `trip`, `lose_enable`, `restart` (acts),
        `turn` (acts, k whole turns of count), `one_phase` (its next k enables)."""
        dv = self.p.drives[leg]
        if kind in FAULTS:
            setattr(dv, kind, on)
            if kind == "mute" and not on and dv.supply is Supply.DARK:
                dv.fed()  # (a drive that answers again has its supply: one that came by another way, as the dark start's tests bring it)
        elif kind in ("trip", "lose_enable", "restart"):
            getattr(dv, kind)()
        elif kind == "turn":
            dv.turn(k)
        elif kind == "one_phase":
            dv.one_phase = k
        else:
            raise ValueError(
                f"fault {kind!r}: one of {FAULTS + ('trip', 'lose_enable', 'restart', 'turn', 'one_phase')}"
            )

    def usb(self, q, tag):
        self.fw.usb(self.p.t, q, tag)
        self.emit()

    def power(self, action: str):
        ok = self.fw.power(self.p.t, ACTIONS.index(action))
        self.emit()
        return "" if ok else self.fw.err

    def motor(self, on: bool, legs=None) -> None:
        """The motor supply switched: the firmware's pin changed (`emit`). Off: every drive is unpowered, not enabled, its reads unanswered. On: each
        powers up as a SERVO42D does (UP_ANSWER, UP_ENABLE, UP_GAP: the bench of 12-11), each drive at its own times: silent, then answering, then
        saying enabled, and at its power-up's end in its power-up state (DriveLink.cut, answers, powered) whatever it was sent before. A supply switched
        off again meanwhile ends the power-ups under way."""
        self._supply += 1
        gen = self._supply
        up_answer, up_enable, up_gap = UP[self.m.name]
        for dv in self.p.drives if legs is None else [self.p.drives[i] for i in legs]:
            dv.cut()
            if not on:
                continue
            t = self.p.t
            t_enabled = t + self._up.uniform(*up_enable)
            dv._at(t + self._up.uniform(*up_answer), lambda th, dv=dv: gen == self._supply and dv.answers())
            dv._at(t_enabled, lambda th, dv=dv: gen == self._supply and dv.found_enabled(th))
            dv._at(t_enabled + self._up.uniform(*up_gap), lambda th, dv=dv: gen == self._supply and dv.powered(th))

    def step(self):
        t = self.now = self.p.t
        self.run_buses(t)
        self.fw.run(t)
        self.emit()
        self.p.step()

    def run_buses(self, t: float) -> None:
        """The frames due on the wire by `t`, and the unacknowledged ones: the one bus step of both loops (`step`, CMachine's)."""
        for b in self.buses:
            if t >= b.next:
                b.step(t)
        if any(self.stuck):
            self._retransmit()

    def advance(self, t_end: float) -> None:
        """Steps until the plant's clock reaches t_end (`step`'s work only where something is due: a bus frame in flight, the
        firmware's wake; the steps between are the plant's alone)."""
        p, dt = self.p, self.p.dt
        while p.t < t_end:
            due = min([b.next for b in self.buses] + [self.fw.next_wake, t_end])
            s_stop = math.ceil(max(due, p.t) / dt - 1e-9) if math.isfinite(due) else p.s
            if s_stop > p.s:
                p.run_to(s_stop)
            else:
                self.step()

    def snap(self) -> dict:
        fw, g = self.fw, self.fw.get
        st = fw.status(self.p.t)
        rng = range(self.m.n)
        return {
            "state": POWER_STATES[st["state"]],
            "fault": st["fault"] if st["has_fault"] else "",
            "drives": [["off", "on", "tripped", "clearing"][d] for d in st["drives"]],
            "c": np.array([g(5, i) for i in rng]),
            "q": np.array([g(2, i) for i in rng]),
            "t_read": np.array([g(4, i) for i in rng]),
            "target": np.array([g(6, i) for i in rng]),
            "slot_t": np.array([g(0, i) for i in rng]),
            "send_at": np.array([g(1, i) for i in rng]),
            "slot_k": np.array([g(12, i) for i in rng]),
            "skips": np.array([g(13, i) for i in rng]),
            "asks": np.array([g(16, i) for i in rng]),
            "epoch": np.array([g(17, i) for i in rng]),
            "misses": np.array([g(18, i) for i in rng]),
            "tim_k": int(g(101)),
            "locked": [bool(g(11, i)) for i in rng],
            "period": [g(9, i) for i in rng],
            "phase": [g(8, i) for i in rng],
            "booted": bin(int(g(103))).count("1"),
            "enabled": np.array([bool(g(21, i)) for i in rng]),
            "tripped": np.array([bool(g(22, i)) for i in rng]),
            "usb_t": g(102),
        }


def tap(buses_, wlog: Record) -> None:
    """Note every frame put on a bus: (time sent, bus, data bytes)."""
    for k, b in enumerate(buses_):
        send = b.send

        def noting(t, ident, data, fn, send=send, k=k):
            wlog.append((t, k, len(data)))
            return send(t, ident, data, fn)

        b.send = noting
