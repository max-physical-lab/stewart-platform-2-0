"""The machine a served hub has while its G474 is not plugged in: there is no pipe and no drive, so there is nothing to read
and nothing to send. The session stays up for the pages: its status is a fault that says why, the frames carry the link state `no_device`,
and every command that would drive or calibrate refuses with the code `no_device` (host/served/realcmd.py). host/served/relink.py takes over when the
device comes.
"""

from __future__ import annotations

import math

import numpy as np


from host.base.linkvocab import Status
from host.machine.machine import DiagRefused


# why no session is open on the device (`AbsentMachine.cause`, sorted by host/served/relink.py cause_of; host/safety/boardstate.py says each to the pages):
#   no_board   no USB device with the G474's serial is plugged in (machsel.NoDevice; the port went: Unplug)
#   port_held  another process holds the port, or the calibration's lock stayed taken (owner.Owned, CalStore Conflict)
#   refused    the host refuses this machine (machsel.MachineRefused: the calibration gate, the firmware's identity)
#   no_answer  the port opened but the G474 gave no status (a LinkError, a NotReady with the link down)
# (a G474 that answers while its drives give no read is not absent: its session is open, host/served/realpowerup.py)
#   restarting the hub opens the machine again on purpose (an emulator restarted: host/emu/emureset.py)
CAUSES = ("no_board", "port_held", "refused", "no_answer", "restarting")


class AbsentMachine:
    """Duck-typed as the live machine, RtMachine (host/rtclient/machine.py), for what the session and the frames read; nothing here touches a device."""

    msg = None
    qok = 0
    hold_enable: str | None = None
    has_firmware = False  # (no G474 answers: there are no HEALTH frames)
    zeros_unverified: str | None = None  # (set by the session once the machine is up: the live machine)
    zeros_injected: str | None = (
        None  # (the live machine's: a live test's injected doubt; no device, so only the flag is kept)
    )
    clock = None  # (the live machine's link clock: none while no device is there)
    client = None  # (RtMachine.client, the connection to its daemon)
    adoptable: frozenset = frozenset()
    expect = 0
    reader_failed: str | None = None  # (the live machine's: a device's reader thread; none here)
    link = None  # (RtMachine.link, the AUX facade: none while no device is there)
    calib = None  # (the session sets it: Session.calib is the machine's; the live machine's is its own)

    def __init__(self, why: str, cause: str = "no_board"):
        self.update(why, cause)
        self.lost = f"no device: {why}"
        # (no device: nothing was sent, missed or lost: the counters are unknown, as RtMachine.stats before telemetry)
        self.stats: dict = dict.fromkeys(
            (
                "sent",
                "dropped",
                "status",
                "missed",
                "bad",
                "bad_q",
                "losses",
                "reconnects",
                "max_gap",
                "log_errors",
                "raw_dropped",
            )
        )

    def update(self, why: str, cause: str = "no_board") -> None:
        """The reason the device is still not here (a retry's last word: host/served/relink.py) and its cause (CAUSES)."""
        self.why, self.cause, self.lost = why, cause, f"no device: {why}"
        self._reason = (cause, why)

    def reason(self) -> tuple[str, str]:
        """(cause, why) as one read (the frames' thread reads while the relink writes: one tuple, never a torn mix)."""
        return self._reason

    def status(self) -> Status:
        nan = np.full(6, math.nan)
        return Status(t=nan, q=nan, state="fault", drives=("off",) * 6, fault=self.lost, clearable=False)

    def send(self, q, t: float | None = None) -> None:
        return None  # (nothing to send to: the frames say no device)

    def health(self) -> list:
        return []  # (no G474: no diagnostic frames)

    def current_health(self) -> None:
        return None  # (no G474: no fresh frame)

    def power(self, action: str, leg: int | None = None) -> None:
        raise ValueError(f"no_device: {self.why}")

    def diag(self, wait: float = 1.0) -> dict:
        raise DiagRefused("no_link", self.why)

    def esp(self, text: str, wait: float = 0.5) -> dict:
        raise ValueError(f"no_device: {self.why}")

    def fan(self, level: int):
        raise ValueError(f"no_device: {self.why}")

    def light(self, level: int):
        raise ValueError(f"no_device: {self.why}")

    def motor_power(self, level: int):
        raise ValueError(f"no_device: {self.why}")

    def motor_supply(self) -> None:
        return None

    def host_silence(self) -> None:
        return None

    def motion_hold(self) -> None:
        return None

    def resume_motion(self, cone=None) -> None:
        pass  # (no G474: no hold to end)

    def esp_flash(self, image: bytes) -> dict:
        raise ValueError(f"no_device: {self.why}")

    def esp_lines(self, n: int = 20) -> list[dict]:
        return []

    def holds(self, cfg: int) -> bool:
        return False

    def close(self, stop: bool = True) -> None:
        return None
