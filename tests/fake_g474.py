"""A scripted G474 on a pty, for the link's supervision tests (no simulator): it answers CONFIG and POWER,
streams a STATUS at `hz`, records every TARGET, and can go silent, deaf, or away. A POWER is refused where the firmware refuses it:
the states are the C core's own answer (`not_from`), so this fake cannot accept what the board would not (#847). What it leaves out:
drives that trip, a platform that moves, and `enabling` (an Enable is `on` at once)."""

import functools
import math
import os
import threading
import time
import tty

import numpy as np

from host.emu.corebuild import BUILD
from hwc.motor.emu import lib
from hwc.motor import wire
from hwc.motor.linkvocab import LinkClosed
from hwc.motor.emu.ptyio import FdTransport
from hwc.motor.linkvocab import ACTIONS, STATES, Status
from host.base.machines import STEWART
from hwc.motor.linkvocab import MPWR_OFF, MPWR_ON, NO_TURN
from host.base.machines import QOK_ALL


@functools.cache
def not_from(state: str, action: str) -> str | None:
    """The firmware's refusal (firmware/g474/core/fw_power.c) of `action` in `state` with no drive tripped and none found enabled, or None
    where the state allows it: asked of the C core itself, forced into that state. (Its other refusals are about drives a bare core has not heard.)"""
    fw = lib.FwC(BUILD, 0.0)
    fw.force_state(STATES.index(state))
    if fw.power(0.0, ACTIONS.index(action)) or not (action == "clear" or "not while" in fw.err):
        return None
    return fw.err


class FakeG474:
    def __init__(
        self,
        hz: float = 400.0,
        state: str = "off",
        fw: int = 0xF00D,
        mute: bool = False,
        cfg: int = 0,
        usb_fault: float | None = None,
        qok: int = 0x3F,
        adopted: bool = False,
        supply_on: bool = True,  # the motor supply's switch (MPWR): off is the dark start (#512): a fault with no drive powered
        drives_off: bool = False,  # every drive reports off whatever the switch says (the MPWR query is then the only evidence of power)
    ):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.device, self.tp = os.ttyname(self.slave), FdTransport(self.master, own=False, drop_when_full=True)
        self._out = (
            bytearray()
        )  # the bytes the pty has not taken yet: a REPLY, or the rest of a frame it took part of (a frame is never cut)
        self.hz, self.state, self.fw, self.cfg, self.usb_fault = hz, state, fw, cfg, usb_fault
        self.fault: str | None = None
        self.tgt = self.ack = 0
        self.qok = qok  # STATUS.qok
        self.adopted = adopted  # booting with drives it found enabled at power-up (they report on)
        self.supply_on, self.drives_off = supply_on, drives_off
        self.reboots: list[int | None] = []
        self.rx_t = time.monotonic()  # the last valid frame applied (the firmware's USB_FAULT clock)
        self.refuse: dict[str, str] = {}  # action -> reason
        self.sticky_cfg = False  # CONFIG is answered ok but the G474 keeps reporting the CRC it had
        self.refuse_config: str | None = None  # a reason: CONFIG is refused (ok=0) whatever the state
        self.mute, self.deaf = mute, False
        self.power_deaf = False  # a POWER only is not heard (no REPLY, not recorded); STATUS and the handshake keep flowing, so the link stays up
        self.targets, self.powers, self.configs = [], [], []
        self.origins: list = []  # ORIGIN frames received (wire.OriginCmd); each applied when the G474 is off with every angle (the firmware's rule)
        self.origin_crcs: list[int] = []  # The board's CRC immediately after each accepted ORIGIN.
        self.drop_next_origin_reply = False  # Apply the command and continue STATUS without sending its reply.
        self.last_config: wire.ConfigCmd | None = (
            None  # the CONFIG the G474 accepted last: an ORIGIN relabels that wiring's turns
        )
        self.q = np.zeros(6)
        self.seq = 0
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def connect(self) -> FdTransport:
        try:
            return FdTransport(os.open(self.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK))
        except OSError as e:
            raise LinkClosed(str(e)) from e

    def _put(self, msg) -> None:
        """A frame goes whole or not at all, as a USB packet does. A STATUS the pty takes none of is dropped (a G474 does not wait for a PC that
        does not read). A REPLY is never dropped: it queues behind what the pty has not taken, and a frame the pty takes part of keeps its rest
        queued, so nothing is written past a cut frame (a cut frame desyncs the host's decoder and swallows the frames behind it: a full pty lost
        a REPLY in test_config_reference's keeper case). The queue drains in `_run`, so the fake keeps reading the host meanwhile."""
        data = bytes(wire.encode(msg, STEWART))
        if isinstance(msg, wire.Reply):
            self._out += data
            self._flush()
        elif (
            not self._out
        ):  # (a status while a REPLY or a cut frame waits is dropped; one the pty takes none of is dropped too)
            done = self._write(data)
            if 0 < done:
                self._out += data[done:]

    def _flush(self) -> None:
        if self._out:
            del self._out[: self._write(bytes(self._out))]

    def _write(self, data: bytes) -> int:
        """As much of `data` as the pty takes now (0 when full). A closed pipe takes all of it: nothing more is kept."""
        try:
            return os.write(self.master, data)
        except BlockingIOError:
            return 0
        except OSError:
            return len(data)

    def _status(self) -> wire.StatusMsg:
        now = time.monotonic()
        st = Status(
            np.full(6, now),
            self.q.copy(),
            self.state,
            (
                "on"
                if not self.drives_off
                and (
                    self.state in ("on", "stopped")
                    or (self.state == "fault" and self.supply_on)
                    or (self.adopted and self.state == "booting")
                )
                else "off",
            )
            * 6,
            self.fault,
            False,
            now,
            math.nan,
        )
        self.seq = (self.seq + 1) & 0xFFFF
        return wire.StatusMsg(self.seq, st, self.fw, self.cfg, self.tgt, self.ack, self.qok)

    def _config(self, m: wire.ConfigCmd) -> None:
        """CONFIG (hwc/motor/wire.py): accepted only off or booting, unless the test refuses it on purpose."""
        self.configs.append(m)
        self.ack = m.seq
        if self.refuse_config is not None or self.state not in ("off", "booting"):
            self._put(wire.Reply(m.seq, False, self.refuse_config or f"config: not while {self.state}"))
            return
        self.cfg = self.cfg if self.sticky_cfg else m.crc
        self.last_config = m
        self._put(wire.Reply(m.seq, True))

    def _origin(self, m: wire.OriginCmd) -> None:
        """ORIGIN (the firmware's fw_origin): applied only off or stopped with every angle; the CRC it then reports is the wiring's with the turns set."""
        self.origins.append(m)
        self.ack = m.seq
        if self.last_config is None or self.state not in ("off", "stopped") or self.qok != 0x3F:
            self._put(wire.Reply(m.seq, False, f"origin: not while {self.state} with qok {self.qok:#x}"))
            return
        c = self.last_config
        turns = tuple(c.turns[i] if t == NO_TURN else t for i, t in enumerate(m.turns))
        self.last_config = wire.ConfigCmd(c.seq, c.addr, c.sign, turns, c.current)
        self.cfg = self.last_config.crc
        self.origin_crcs.append(self.cfg)
        if self.drop_next_origin_reply:
            self.drop_next_origin_reply = False
            return
        self._put(wire.Reply(m.seq, True))

    def _refusal(self, action: str, leg: int | None) -> str | None:
        """Why the firmware refuses this POWER now (fw_power, fw_reboot), None where it takes it."""
        if action in self.refuse:
            return self.refuse[action]
        if not self.supply_on and action != "stop":
            return f"{action}: the motor supply is off (switch it on: MPWR)"
        if action == "reboot":
            if self.state not in ("off", "fault"):
                return f"reboot: not while {self.state} (off or fault only)"
            return (
                f"reboot: leg {leg}'s crank angle is known (qok 1): it is not taken from the landing again"
                if self.qok >> (leg or 0) & 1
                else None
            )
        if action == "stop" and self.state == "booting" and self.adopted:
            return None
        if (why := not_from(self.state, action)) is None and action == "enable" and self.qok != QOK_ALL:
            return "enable: legs have no crank angle (qok 0): Release, then reboot the legs"
        return why

    def _power(self, m: wire.PowerCmd) -> None:
        if self.power_deaf:
            return
        self.powers.append(m.action)
        self.ack = m.seq
        why = self._refusal(m.action, m.leg)
        if m.action == "reboot":
            self.reboots.append(m.leg)
        elif why is None and (
            m.action != "stop" or (self.supply_on and self.state != "booting")
        ):  # (a Stop brakes; a boot, or a dark fault, goes on)
            self.state = {"enable": "on", "release": "off", "stop": "stopped"}[m.action]
        self._put(wire.Reply(m.seq, why is None, why or ""))

    def _run(self) -> None:
        dec, due = wire.Decoder(STEWART), time.monotonic()
        while not self._stop.is_set():
            self._flush()  # (what the pty did not take before: a REPLY, the rest of a frame, goes as soon as it has room)
            try:
                data = self.tp.read(max(0.0, min(due - time.monotonic(), 0.02)))
            except OSError:
                break
            for m in dec.feed(data):
                if self.deaf:
                    continue
                self.rx_t = time.monotonic()
                if isinstance(m, wire.Target):
                    self.targets.append(m)
                    self.tgt = (self.tgt + 1) & 0xFFFF
                    if self.state == "on":
                        self.q = m.q.copy()
                elif isinstance(m, wire.ConfigCmd):
                    self._config(m)
                elif isinstance(m, wire.OriginCmd):
                    self._origin(m)
                elif isinstance(
                    m, wire.MpwrCmd
                ):  # the motor supply's switch: a query, or an on/off (the dark start, #512)
                    if m.level in (MPWR_ON, MPWR_OFF):
                        self.supply_on = m.level == MPWR_ON
                    self._put(wire.MpwrState(on=self.supply_on, ms=0, dwell_ms=0, seq=m.seq))
                elif isinstance(m, wire.PowerCmd):
                    self._power(m)
            if self.usb_fault and self.state == "on" and time.monotonic() - self.rx_t > self.usb_fault:
                self.state, self.fault = (
                    "fault",
                    f"host silent for {self.usb_fault * 1e3:.0f} ms",
                )  # (the firmware's USB_FAULT)
            if time.monotonic() >= due:
                if not self.mute:
                    self._put(self._status())
                due = max(due + 1 / self.hz, time.monotonic() - 0.05)

    def close(self) -> None:
        self._stop.set()
        self.thread.join(2)
        for fd in (self.master, self.slave):
            try:
                os.close(fd)
            except OSError:
                pass
