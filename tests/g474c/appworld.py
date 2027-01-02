"""The C firmware as the PC sees it: bytes. `AppAdapter` is the core's test interface (tests/g474c/world.py CWorld) over
the whole app (firmware/g474/core/fw_app.c): a host frame goes in as a hwc/motor/wire.py Target, a power command as a PowerCmd, a CONFIG as
a ConfigCmd, and what comes back is read off the USB bytes with hwc/motor/wire.py's own decoder. Every STATUS the app sends
is checked against the core's status at that instant."""

from __future__ import annotations

import math

import numpy as np

from hwc.motor import wire
from host.link.calmodel import Calib

from host.emu import applib as A
from host.emu.corebuild import BUILD
from hwc.motor.emu import app
from host.base.machines import STEWART


def q32(x) -> np.ndarray:
    return np.asarray(x, np.float32).astype(float)


def us(t: float) -> float:
    return round(t * 1e6) * 1e-6


class AppAdapter(app.AppC):
    def __init__(self, *a, check=True, **k):
        super().__init__(BUILD, *a, **k)
        self.prove(False)  # as the bare core it is compared with (hwc/motor/emu/c/sim_lib.c sl_fw_new)
        self.n_seq, self.check, self.statuses, self.last = 0, check, 0, wire.Reply(0, True, "")
        self.last_status_seq, self.last_msg = None, None
        self.health: list = []  # every HEALTH frame the core sent (hwc/motor/wire.py HealthMsg), in order

    def _next(self) -> int:
        self.n_seq = (self.n_seq + 1) & 0xFFFF
        return self.n_seq

    def usb(self, t: float, q, tag: float, tagged: bool = True) -> None:
        self.rx(t, wire.encode(wire.Target(tag if tagged else math.nan, np.asarray(q, float)), STEWART))

    def _send(self, t: float, msg) -> wire.Reply:
        self.rx(t, wire.encode(msg, STEWART))
        got = [m for m in self.messages() if isinstance(m, wire.Reply)]  # (a STATUS read here is seen by run's check)
        assert len(got) == 1 and got[0].seq == msg.seq, got
        self.last = got[0]
        return got[0]

    def power(self, t: float, action: int, leg: int | None = None) -> bool:
        return self._send(t, wire.PowerCmd(self._next(), wire.ACTIONS[action], leg)).ok

    def config(self, t: float, calib: Calib) -> wire.Reply:
        return self._send(t, calib.config(self._next()))

    def origin(self, t: float, turns) -> wire.Reply:
        return self._send(t, wire.OriginCmd(self._next(), tuple(turns)))

    def motion(self, t: float, epoch: int) -> wire.Reply:
        """A MOTION naming host-silence hold `epoch` (HEALTH quiet's count): the host's explicit request for a new motion (SC3, #1199)."""
        return self._send(t, wire.MotionCmd(self._next(), epoch))

    def run(self, t: float) -> None:
        super().run(t)
        for m in self.messages():
            if isinstance(m, wire.HealthMsg):
                self.health.append(m)
            if isinstance(m, wire.StatusMsg):
                self.statuses += 1
                self.last_msg = m
                if self.check:
                    self._check(m, t)

    err = property(lambda s: s.last.text)

    def _check(self, m: wire.StatusMsg, t: float) -> None:
        if self.last_status_seq is not None:
            assert m.seq == (self.last_status_seq + 1) & 0xFFFF, "a STATUS was lost"
        self.last_status_seq = m.seq
        st, s = self.status(t), m.status
        assert wire.STATES.index(s.state) == st["state"] and [A.DRIVE_C[d] for d in s.drives] == st["drives"]
        assert s.clearable == st["clearable"] and s.fault == (st["fault"] if st["has_fault"] else None)
        for got, want, tol in (
            (s.t, st["t"], 1e-6),
            (s.q, q32(st["q"]), 0.0),
            (np.array([s.now, s.off]), np.array([st["now"], st["off"]]), 1e-6),
        ):
            assert np.allclose(got, want, atol=tol, rtol=0, equal_nan=True), (got, want)
        assert m.fw == 0xC0DE and m.cfg == self.cfg_crc and m.qok == st["qok"]
        assert m.tgt == int(self.count(2)) & 0xFFFF and m.ack == self.ack, (m.tgt, m.ack)
