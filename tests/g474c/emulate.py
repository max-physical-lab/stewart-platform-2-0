"""The C firmware (core + USB codec, tests/g474c/applib.py AppC) as a G474 on a pty, for host/realmachine.py: the host's
real-link code talks bytes (host/wire.py) to the firmware's own codec, which drives the same SERVO42D models and CAN
buses the co-simulation uses (tests/g474c/world.py CWorld: a crude shaft under each drive, not the MuJoCo plant).
Like host/emulator.py it runs on the link clock (host/linkio.py Clock): the world steps to the clock's time between
reads. Faults for tests are attributes: `mute` (the uplink goes silent), `deaf` (host frames are ignored); `reboot`
is a power-up of the firmware with the drives as they were (a watchdog reset, a power glitch)."""

from __future__ import annotations

import os
import threading
import tty

import numpy as np

from host.calib import IDENTITY, Calib
from host.linkio import Clock, FdTransport, LinkClosed
from tests.conftest import cold_clocks

from . import applib as A
from .settings import SettingsWorld

STEPS = 400  # plant steps between two looks at the pty
TURN = 2 * np.pi / 16  # one motor turn, in crank rad


class CEmulator:
    def __init__(self, clock: Clock, seed: int = 3, fw_id: int = 0xC0DE, legmap=IDENTITY.legmap, sign=IDENTITY.sign):
        """A cold machine lying at `land` (crank rad per leg, a few turns off zero), encoders offset by `abs0`, wired as
        `legmap`/`sign`. The firmware knows none of it: `self.calib` is what the host's calibration says (the turn counts)."""
        rng = np.random.default_rng(seed)
        abs0, land = rng.uniform(-0.4, 0.4, 6), rng.uniform(-0.9, 0.5, 6)
        want = land + np.array(sign) * abs0 / 16  # what the encoders say the crank is
        self.calib = Calib(tuple(legmap), tuple(sign), tuple(int(k) for k in np.floor(want / TURN)), (0.0,) * 6)
        self.clock, self.fw_id, self.mute, self.deaf = clock, fw_id, False, False
        self.world = SettingsWorld(abs0, None, np.array(sign) * 16 * land, cold_clocks(seed), fw=self._app(0.0, 0), addr=list(legmap))
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.device = os.ttyname(self.slave)
        self.tp = FdTransport(self.master, own=False, drop_when_full=True)
        self.stats = {"up": 0, "down": 0, "dropped": 0}
        self._stop, self._lock = threading.Event(), threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.c0 = clock.now()
        self.thread.start()

    def _app(self, now: float, reset: int) -> A.AppC:
        return A.AppC(now, reset, fw_id=self.fw_id, hardened=True)  # (no calibration: the boot waits for the host's CONFIG; the real build's safety layer on)

    def connect(self) -> FdTransport:
        try:
            return FdTransport(os.open(self.device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK))
        except OSError as e:
            raise LinkClosed(str(e)) from e

    @property
    def app(self) -> A.AppC:
        return self.world.fw  # pyright: ignore[reportReturnType]

    @property
    def state(self) -> str:
        with self._lock:
            return self.app.state

    def reboot(self, reset: int) -> None:
        """The firmware powers up again (reset cause `reset`: tests/g474c/applib.py), the drives and the shafts as they are."""
        with self._lock:
            w = self.world
            w.fw = self._app(w.p.t, reset)
            w.sent.clear()

    def _run(self) -> None:
        w = self.world
        while not self._stop.is_set():
            with self._lock:
                behind = self.clock.now() - self.c0 - w.p.t
                for _ in range(STEPS):
                    if w.p.t >= self.clock.now() - self.c0:
                        break
                    w.step()
                out = self.app.up_bytes()
            if out and not self.mute:
                try:
                    self.tp.write(out)
                    self.stats["up"] += len(out)
                except LinkClosed:
                    self.stats["dropped"] += len(out)
            try:
                data = self.tp.read(0.0 if behind > 0 else min(self.clock.wall(-behind), 0.005))
            except LinkClosed:
                break
            if data and not self.deaf:
                with self._lock:
                    self.app.rx(w.p.t, data)
                    w._emit()
                self.stats["down"] += len(data)

    def close(self) -> None:
        self._stop.set()
        self.thread.join(5)
        for fd in (self.master, self.slave):
            try:
                os.close(fd)
            except OSError:
                pass
