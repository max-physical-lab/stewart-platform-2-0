"""`PyMachineStub`: a RealMachine with no link, the double of the Python machine. Only the tests that still exercise the Python machine build it:
the RtMachine double (tests/machinestub.py `MachineStub`) is the default. This file is frozen with the Python tick and the cut deletes it
(docs/parity/rtcore.json old_paths). A test subclasses it and writes only what it drives.

Built by RealMachine's own constructor, so a field the product adds is on every double in the same commit (#1179). The facts a RealMachine reads
from its link are answered here by a healthy, idle G474 that is off. `send`, `power` and `motor_power` are not answered: a double that is driven
writes them."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

import numpy as np

from host.link import wire
from host.base.linkvocab import Status
from host.machine import realmachine


class PyMachineStub(realmachine.RealMachine):
    link: Any = None  # no device (ServedMachine.link)
    msg: Any = None  # no STATUS message kept
    lost: Any = None
    qok: Any = wire.QOK_ALL
    has_firmware: Any = False
    stats: Any = {}
    expect: Any = 0
    clock: Any = SimpleNamespace(now=time.monotonic, sleep=time.sleep)
    log: Any = SimpleNamespace(add=lambda *a, **k: None)
    jumps: Any = 0
    driven_jumps: Any = ()
    rx: Any = 0.0
    calib: Any = None
    adoptable: Any = frozenset()
    lock_wait: Any = 0.0

    def __init__(self) -> None:
        with (
            mock.patch.object(realmachine, "LinkCore", lambda *a: SimpleNamespace()),
            mock.patch.object(realmachine, "Supervisor", lambda link: None),
        ):
            super().__init__(cast(Any, None), cast(Any, None))
        del self.link  # (the class's answers: None, or the double's own class attribute)

    def status(self) -> Status:
        return Status(np.zeros(6), np.zeros(6), state="off")

    def motion_read_refusal(self) -> str | None:
        return None  # a healthy G474: its position reads are fresh (host/machine/realmachine.py, #1364)

    def holds(self, cfg: int) -> bool:
        return False

    def health(self) -> list:
        return []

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
