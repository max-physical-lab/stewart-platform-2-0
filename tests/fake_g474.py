"""A scripted G474 on a pty, for the link's supervision tests (no simulator): it answers CONFIG and POWER,
streams a STATUS at `hz`, records every TARGET, and can go silent, deaf, or away."""

import math
import os
import threading
import time
import tty

import numpy as np

from host import wire
from host.linkio import FdTransport, LinkClosed
from host.machine import Status


class FakeG474:
    def __init__(self, hz: float = 400.0, state: str = "off", fw: int = 0xF00D, mute: bool = False):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.device, self.tp = os.ttyname(self.slave), FdTransport(self.master, own=False, drop_when_full=True)
        self.hz, self.state, self.fw, self.cfg = hz, state, fw, 0
        self.refuse: dict[str, str] = {}  # action -> reason
        self.mute, self.deaf = mute, False
        self.targets, self.powers, self.configs = [], [], []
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
        st = Status(np.full(6, now), self.q.copy(), self.state, ("on" if self.state in ("on", "stopped") else "off",) * 6, None, False,
                    now, math.nan)
        self.seq = (self.seq + 1) & 0xFFFF
        return wire.StatusMsg(self.seq, st, self.fw, self.cfg)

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
                if isinstance(m, wire.Target):
                    self.targets.append(m)
                    if self.state == "on":
                        self.q = m.q.copy()
                elif isinstance(m, wire.ConfigCmd):
                    self.configs.append(m)
                    self.cfg = m.crc
                    self._put(wire.Reply(m.seq, True))
                elif isinstance(m, wire.PowerCmd):
                    self.powers.append(m.action)
                    why = self.refuse.get(m.action)
                    if why is None:
                        self.state = {"enable": "on", "release": "off", "stop": "stopped", "clear": "off"}[m.action]
                    self._put(wire.Reply(m.seq, why is None, why or ""))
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
