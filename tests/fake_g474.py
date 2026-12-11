"""A scripted G474 on a pty, for the link's supervision tests (no simulator): it answers CONFIG and POWER,
streams a STATUS at `hz`, records every TARGET, and can go silent, deaf, or away."""

import math
import os
import threading
import time
import tty

import numpy as np

from host.link import wire
from host.link.linkio import FdTransport, LinkClosed
from host.link.wiremsg import Status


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
    ):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.device, self.tp = os.ttyname(self.slave), FdTransport(self.master, own=False, drop_when_full=True)
        self.hz, self.state, self.fw, self.cfg, self.usb_fault = hz, state, fw, cfg, usb_fault
        self.fault: str | None = None
        self.tgt = self.ack = 0
        self.qok = qok  # STATUS.qok
        self.adopted = adopted  # booting with drives it found enabled at power-up (they report on)
        self.reboots: list[int | None] = []
        self.rx_t = time.monotonic()  # the last valid frame applied (the firmware's USB_FAULT clock)
        self.refuse: dict[str, str] = {}  # action -> reason
        self.sticky_cfg = False  # CONFIG is answered ok but the G474 keeps reporting the CRC it had
        self.refuse_config: str | None = None  # a reason: CONFIG is refused (ok=0) whatever the state
        self.mute, self.deaf = mute, False
        self.targets, self.powers, self.configs = [], [], []
        self.origins: list = []  # ORIGIN frames received (wire.OriginCmd); each applied when the G474 is off with every angle (the firmware's rule)
        self.last_config: wire.ConfigCmd | None = None  # the CONFIG the G474 accepted last: an ORIGIN relabels that wiring's turns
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
        try:
            self.tp.write(wire.encode(msg))
        except OSError:
            pass

    def _status(self) -> wire.StatusMsg:
        now = time.monotonic()
        st = Status(
            np.full(6, now),
            self.q.copy(),
            self.state,
            ("on" if self.state in ("on", "stopped", "fault") or self.adopted and self.state == "booting" else "off",) * 6,
            self.fault,
            False,
            now,
            math.nan,
        )
        self.seq = (self.seq + 1) & 0xFFFF
        return wire.StatusMsg(self.seq, st, self.fw, self.cfg, self.tgt, self.ack, self.qok)

    def _config(self, m: wire.ConfigCmd) -> None:
        """CONFIG (host/link/wire.py): accepted only off or booting, unless the test refuses it on purpose."""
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
        turns = tuple(c.turns[i] if t == wire.NO_TURN else t for i, t in enumerate(m.turns))
        self.last_config = wire.ConfigCmd(c.seq, c.addr, c.sign, turns, c.current)
        self.cfg = self.last_config.crc
        self._put(wire.Reply(m.seq, True))

    def _run(self) -> None:
        dec, due = wire.Decoder(), time.monotonic()
        while not self._stop.is_set():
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
                elif isinstance(m, wire.PowerCmd):
                    self.powers.append(m.action)
                    self.ack = m.seq
                    why = self.refuse.get(m.action)
                    if m.action == "reboot":
                        self.reboots.append(m.leg)
                    elif why is None:
                        self.state = {"enable": "on", "release": "off", "stop": "stopped", "clear": "off"}[m.action]
                    self._put(wire.Reply(m.seq, why is None, why or ""))
            if self.usb_fault and self.state == "on" and time.monotonic() - self.rx_t > self.usb_fault:
                self.state, self.fault = "fault", f"host silent for {self.usb_fault * 1e3:.0f} ms"  # (the firmware's USB_FAULT)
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
