"""`MachineStub`: an RtMachine with no daemon, the base of every machine double. A test subclasses it and writes only what it drives.

Built by RtMachine's own constructor (no daemon starts until `open()`), so a field the product adds is on every double in the same commit (#1179).
The facts an RtMachine reads from its link or its daemon are answered here by a healthy, idle G474 that is off; tests/test_stub_conformance.py
refuses a new link-backed property that is not, and an override that does not take the method's arguments. `send`, `power` and `motor_power`
are not answered: a double that is driven writes them."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from host.link import wire
from host.base.linkvocab import Status
from host.rtclient.machine import RtMachine


class MachineStub(RtMachine):
    link: Any = None  # no device (ServedMachine.link)
    msg: Any = None  # no STATUS message kept
    lost: Any = None
    client: Any = None  # no daemon client
    reader_failed: Any = None  # no daemon to fail
    qok: Any = wire.QOK_ALL
    has_firmware: Any = False
    stats: Any = {}
    expect: Any = 0
    t_off: Any = 0.0
    clock: Any = SimpleNamespace(now=time.monotonic, sleep=time.sleep)
    log: Any = SimpleNamespace(add=lambda *a, **k: None)
    jumps: Any = 0
    rx: Any = 0.0
    calib: Any = None
    adoptable: Any = frozenset()
    lock_wait: Any = 0.0

    def __init__(self) -> None:
        super().__init__(cast(Any, None), cast(Any, None), cast(Any, None))
        # RtMachine sets these per instance: the class's answers (None, or the double's own) stand instead
        del self.link, self.log, self.clock

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state="off")

    def holds(self, cfg: int) -> bool:
        return False

    def health(self) -> list:
        return []

    def current_health(self) -> None:
        return None

    def host_silence(self) -> None:
        return None

    def motion_hold(self) -> None:
        return None

    def resume_motion(self) -> None:
        pass

    def motor_supply(self) -> None:
        return None  # no switch, as AbsentMachine answers

    def hear(self, meter) -> None:
        pass

    def close(self, stop: bool = True) -> None:
        pass
