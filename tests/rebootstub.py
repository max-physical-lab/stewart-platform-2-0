"""A stand-in G474 whose drives answer and do not boot, on a stepped clock, and a session that waits for them, looked at as the Powerup looks
(host/served/realreprobe.py power_step): tests/test_reboot_limit.py, tests/test_reboot_refused.py. The C firmware's own version of it is
tests/test_reboot_limit_emu.py."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from hwc.motor.linkvocab import Status, Unanswered
from host.served import realturn
from host.served.realpowerup import FAST_PERIOD
from host.served.realreprobe import Waiting, power_step
from hwc.serve.machine.reading import Reading
from tests.livestub import host_stub, session_stub
from tests.machinestub import MachineStub

NAN = float("nan")
LEG = 1
OTHER = 4


class Drives(MachineStub):
    """A G474 with the drive heartbeat (#412), in fault: the legs of `broken` have no crank angle and their boots fail after `boot_s`; those of
    `enabled` have none and are found enabled at each boot, then held (fw_boot.c adopted_at); those of `named` are ambiguous until a q_ref comes.
    A leg is not reported `back` while its own boot runs (fw_ping.c silent) or its drive is not `heard`, and a Release in fault is refused while a
    leg's boot has not ended well (`unbooted`: fw_power.c power_release)."""

    def __init__(self, broken=(LEG,), enabled=(), named=(), unbooted=()) -> None:
        super().__init__()
        self.t, self.boot_s = 0.0, 0.2
        self.broken, self.enabled, self.named, self.unbooted = set(broken), set(enabled), set(named), set(unbooted)
        self.silent = self.broken | self.enabled | self.named
        self.on = set(enabled)
        self.heard = set(range(6))
        self.booting: dict[int, float] = {}
        self.state = "fault"
        self.heartbeat = True
        self.supply = "on"
        self.refuses: dict[str, str] = {}  # an action -> the G474's words
        self.deaf = False  # a POWER gets no reply while STATUS flows
        self.sent: list[tuple[float, str, int | None]] = []
        self.configs: list[dict[int, float]] = []

    def _booted(self, leg: int) -> None:
        if leg in self.broken:
            self.state = "fault"
            return
        self.unbooted.discard(leg)
        if leg in self.enabled:
            self.on.add(leg)
            self.state = "fault"
        else:
            self.silent.discard(leg)

    def status(self) -> Status:
        for leg in [leg for leg, end in self.booting.items() if self.t >= end]:
            del self.booting[leg]
            self._booted(leg)
        back = tuple(i for i in sorted(self.silent & self.heard) if i not in self.booting)
        return Status(
            np.zeros(6),
            np.array([NAN if i in self.silent else 0.1 for i in range(6)]),
            state=self.state,
            drives=tuple("on" if i in self.on else "off" for i in range(6)),
            fault="leg 1: setting 0x83 refused" if self.state == "fault" else None,
            back=(back if self.state in ("off", "fault") else ()) if self.heartbeat else None,
        )

    def power(self, action, leg=None) -> None:
        self.sent.append((round(self.t, 6), action, leg))
        if self.deaf:
            raise Unanswered(f"power {action}: no reply to command 3")
        if action in self.refuses:
            raise ValueError(self.refuses[action])
        if action == "release":
            if self.state == "fault" and self.unbooted:
                raise ValueError("release: the boot failed, there are no origins")
            self.on.clear()
            self.state = "off"
        elif action == "reboot":
            assert leg is not None and leg not in self.on, "the G474 reboots one leg, and none whose drive is on"
            self.booting[leg] = self.t + self.boot_s
            self.unbooted.add(leg)

    def health(self) -> list:
        return [(0.0, SimpleNamespace(ambiguous=tuple(0.02 if i in self.named else None for i in range(6))))]

    def current_health(self):
        return self.health()[-1]

    def config_ref(self, q_ref) -> None:
        assert self.state == "off", "a q_ref is taken with the drives off only"
        self.configs.append(dict(q_ref))
        self.named -= set(q_ref)

    def motor_supply(self):
        return self.supply

    def mend(self, leg: int) -> None:
        self.broken.discard(leg)

    def reboots(self, leg: int = LEG) -> list[float]:
        return [t for t, action, i in self.sent if (action, i) == ("reboot", leg)]

    def count(self, action: str) -> int:
        return [a for _, a, _ in self.sent].count(action)


def waiting(m: Drives):
    """A session that waits for `m`'s legs on `m`'s clock, on the bench (no emulator: a read-again leg wants the camera, which has no pose)."""
    logged: list = []
    s = session_stub(
        machine=m,
        clock=SimpleNamespace(now=lambda: m.t, sleep=lambda dt: setattr(m, "t", m.t + dt)),
        host=host_stub(),
        calib=SimpleNamespace(zero_error=np.zeros(6)),
        log=SimpleNamespace(add=lambda kind, **kw: logged.append((kind, kw))),
    )
    s.host.enc = Reading(*np.zeros((3, 6)))
    s.waiting = Waiting(sorted(m.silent), "legs give no read", None, True)
    return s, logged


def look(s, m: Drives, seconds: float) -> None:
    """The Powerup's looks for `seconds` of the session's clock. None may fail: what it found would go unsaid (realpowerup.py look)."""
    end = m.t + seconds
    while m.t < end - 1e-9:
        power_step(s)
        m.t += FAST_PERIOD


def reads(m: Drives, leg: int = LEG) -> bool:
    return bool(np.isfinite(m.status().q[leg]))


def handed(s, leg: int = LEG) -> bool:
    view = realturn.waiting_view(s)
    return view is not None and view["turns"].get(str(leg), "").startswith("boot failed")
