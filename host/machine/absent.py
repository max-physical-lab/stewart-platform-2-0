"""The machine a served hub has while its G474 is not plugged in: there is no pipe and no drive, so there is nothing to read
and nothing to send. The session stays up for the pages: its status is a fault that says why, the frames carry the link state `no_device`,
and every command that would drive or calibrate refuses with the code `no_device` (host/served/realcmd.py). host/served/relink.py takes over when the
device comes.
"""

from __future__ import annotations

import math

import numpy as np

from host.link.wiremsg import Status
from host.machine.realmachine import DiagRefused


class AbsentMachine:
    """Duck-typed as host/served/realmachine.RealMachine for what the session and the frames read; nothing here touches a device."""

    msg = None
    qok = 0
    hold_enable: str | None = None
    has_firmware = False  # (no G474 answers: there are no HEALTH frames)
    zeros_unverified: str | None = None  # (set by the session once the machine is up: RealMachine)
    zeros_accuracy: str | None = None
    clock = None  # (RealMachine's link clock: none while no device is there)
    adoptable: frozenset = frozenset()
    expect = 0
    reader_failed: str | None = None  # (RealMachine's: a device's reader thread; none here)

    def __init__(self, why: str):
        self.why = why
        self.lost = f"no device: {why}"
        self.stats: dict = {"sent": 0, "dropped": 0, "status": 0, "missed": 0, "bad": 0, "bad_q": 0, "losses": 0, "reconnects": 0, "max_gap": 0.0, "log_errors": 0, "raw_dropped": 0}

    def update(self, why: str) -> None:
        """The reason the device is still not here (a retry's last word: host/served/relink.py)."""
        self.why, self.lost = why, f"no device: {why}"

    def status(self) -> Status:
        nan = np.full(6, math.nan)
        return Status(t=nan, q=nan, state="fault", drives=("off",) * 6, fault=self.lost, clearable=False)

    def send(self, q, t: float | None = None) -> None:
        return None  # (nothing to send to: the frames say no device)

    def health(self) -> list:
        return []  # (no G474: no diagnostic frames)

    def power(self, action: str, leg: int | None = None) -> None:
        raise ValueError(f"no_device: {self.why}")

    def diag(self, wait: float = 1.0) -> dict:
        raise DiagRefused("no_link", self.why)

    def esp(self, text: str, wait: float = 0.5) -> dict:
        raise ValueError(f"no_device: {self.why}")

    def esp_flash(self, image: bytes) -> dict:
        raise ValueError(f"no_device: {self.why}")

    def esp_lines(self, n: int = 20) -> list[dict]:
        return []

    def holds(self, cfg: int) -> bool:
        return False

    def close(self, stop: bool = True) -> None:
        return None
