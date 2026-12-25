"""The machine behind the host's USB link, as the host sees it.

The PC (host/session/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (q[0], MJCF A qpos;
                     0 at pose 0)
    machine -> host  status(): each drive's last encoder read (crank angle,
                     with its own time); rates are the host's to estimate
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_zero), the leg's sign; speed, acc fixed) and polls the
encoder positions, staggered (controller-g474.md §3, §5; lesson:
estimate rates from each encoder's own timestamps).

Power (`power(action)`: enable, release, stop, clear) and the machine's
state come with the status: the firmware's states (host/link/wire.py STATES),
each drive's, and the fault if any. The host sends crank angles every tick
whatever the state; the firmware acts on them only while on.

The firmware is the G474's C (firmware/g474/core): on the board, and over the
MuJoCo plant in host/emu/cmachine.py CMachine (the simulated machine). Its constants are
fw_cfg.h's (host/base/fwcfg.py const).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Protocol


from hw.drive import DRIVE_TICK

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.fwcfg import QOK_ALL, const
from host.link import wire
from host.link.calmodel import Calib
from host.base.linkvocab import MpwrState, Status
from host.machine.silence import HostSilence

if TYPE_CHECKING:
    from kin.tilt import TiltCone
    from host.base.linkvocab import StatusMsg

FW_TICK = const("TICK")  # s: the G474's F5 timer
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


class EnableGate(Protocol):
    """What the Enable gate reads and sets on a machine: the whole-turn check (host/safety/lastpose.py Keeper attaches itself as
    `enable_check`) and the hold (`hold_enable`: the calibration journal's, or the check's own). RtMachine and CMachine both have them."""

    enable_check: Callable[[], None] | None
    hold_enable: str | None


class BootReference(Protocol):
    """The part of the Enable gate a simulated machine's boot uses: its reference file (`path`) and the seed the boot writes when none is
    there (host/safety/lastpose.py Keeper, built on the machine by its caller)."""

    path: str

    def seed(self, calib: Calib, rev: int | None, angles: Sequence[float] | None = None) -> None: ...


class EnableHeld(ValueError):
    """Enable refused by the gate (`check_enable`): the whole-turn check or a hold says why. A ValueError as every refusal of a power command
    is; a sweep of simulated trials tells a held boot (a trial outcome) from a bug by this type (evals/scenarios.py run)."""


class DiagRefused(ValueError):
    """`diag` refused: `code` names why (streaming: a drive may be on; no_link: no live pipe; busy: the reader or the writer did not let go)."""

    def __init__(self, code: str, why: str):
        super().__init__(f"fw log refused ({code}): {why}")
        self.code = code


# Holds that refuse MOTION and never Enable (#1559): a whole-turn doubt by continuity or a guard trip (lastpose `turn_doubt`), and the plate IMU's
# rotation alarm (lastpose ROTATION_ALARM). Enable commands no
# motion and holds where the encoders read; the motion gate (host/cal/zerogate.py drive_gate) refuses every move while the hold stands. Other
# holds (a calibration write in doubt) still refuse Enable.
MOTION_ONLY_HOLDS = ("turn_doubt", "rotation_alarm")


def enable_held_by_motion_only(held: str) -> bool:
    """A hold that refuses motion but never Enable (MOTION_ONLY_HOLDS, #1559)."""
    return held.split(":", 1)[0] in MOTION_ONLY_HOLDS


def check_enable(m: EnableGate) -> None:
    """The one Enable gate, run by each machine's power("enable") before its POWER frame (RtMachine.power, CMachine.power): the whole-turn
    check first (it may set the hold), then the hold. Refused: EnableHeld (a ValueError) `enable: <why>` (the verdict code is its prefix, powerrules.held_code)."""
    if m.enable_check is not None:
        m.enable_check()
    if m.hold_enable and not enable_held_by_motion_only(m.hold_enable):
        raise EnableHeld(f"enable: {m.hold_enable}")


def enable_held_refusal(qok: int, owed: tuple | None) -> str | None:
    """The Enable refusals a machine with a link makes itself (RtMachine.power, after check_enable): an ORIGIN still owed (the relabel:
    the G474 angles are not the calibration's yet), and a leg with no position after a reset (STATUS.qok). None: none of them."""
    if owed is not None:
        return f"enable: the whole turns are not yet set on the G474 (an ORIGIN is owed: {owed})"
    if qok != QOK_ALL:
        bad = [i for i in range(int(const("N"))) if not qok >> i & 1]
        return (
            f"enable: legs {bad} have no valid position after a reset (STATUS.qok {qok:#04x}): "
            "the platform's pose is unknown; Stop, Release, then `power reboot <leg>` for each of those legs"
        )
    return None


def per_mille(level: float, top: int, who: str) -> int:
    """The wire's level for a page level 0-1 (`top` is the wire's full scale: per mille of the verb's window); ValueError outside 0-1."""
    if not 0.0 <= level <= 1.0:
        raise ValueError(f"{who}: level {level!r}: 0 <= level <= 1")
    return round(level * top)


SLIPPED = "slipped: the camera reads them"  # the slip guard's words (host/calrun/slipguard.py): a doubt that carries them names its legs


def zeros_refusal(unverified: str | None, injected: str | None) -> str | None:
    """The zeros' refusal now, from the machine's two flags: a real doubt (`zeros_unverified`) first, else an injected one (`zeros_injected`, set by
    calrun.zeros.inject); None when neither. The one rule Enable, the zero gate, readiness and frames all read through."""
    return unverified or injected


class MachineView(Protocol):
    """Status, power, and diagnostic facts shared by the served and simulated machines.

    RtMachine (host/rtclient/machine.py) answers over the daemon's link to the G474, AbsentMachine (host/machine/absent.py) while no device is
    plugged in, CMachine (host/emu/cmachine.py) is the simulated G474. host/safety/powerview.py and host/tapes/runlog.py
    read this view. The Enable gate (`check_enable`, run by both machines' power;
    its whole-turn check is the keeper of host/safety/lastpose.py, whose GateMachine is what RtMachine and CMachine both answer).
    """

    def status(self) -> Status: ...

    def power(self, action: str, leg: int | None = None) -> None: ...

    def motor_power(self, level: int) -> MpwrState: ...  # the motor supply's switch (host/machine/motorsupply.py)

    def motor_supply(self) -> str | None: ...  # 'on' / 'off' as the board last said it; None: no switch

    def host_silence(
        self,
    ) -> (
        HostSilence | None
    ): ...  # what the host's silence did, as the board last said it (host/machine/silence.py); None: no fresh HEALTH (not measured)

    @property
    def qok(self) -> int: ...  # STATUS.qok: bit i set = leg i's angle is valid

    @property
    def lost(self) -> str | None: ...  # why the link is down; None while it is up

    @property
    def hold_enable(
        self,
    ) -> (
        str | None
    ): ...  # why Enable is held (the calibration journal, the whole-turn check); None when nothing holds it

    @property
    def has_firmware(
        self,
    ) -> bool: ...  # True: a G474 answers (its health() frames are the machine's); the simulation has none

    def health(self) -> list: ...  # [(host s, wire.HealthMsg)] the G474's diagnostic frames, oldest first

    def current_health(
        self,
    ) -> (
        tuple | None
    ): ...  # the last of health() while it is fresh (host/machine/silence.py current); None: none, or a stale one


class AuxLink(Protocol):
    """The link surface the ESP32-C3 tunnel (host/machine/espaux.py, espota.py) reads: the AUX lines, the link's clock, log, lock and
    command seq. The facade of RtMachine (host/rtclient/machine.py `_AuxLink`) is its one implementation."""

    clock: Clock
    log: EventLog
    cond: threading.Condition
    aux_rx: Sequence[tuple[float, wire.AuxLine]]
    on_aux: Callable[[float, wire.AuxLine, int], None] | None
    lost: str | None
    up: bool

    def write(self, msg: wire.AuxCmd) -> None: ...

    def _next(self) -> int: ...

    def _mark_waiting(self, seq: int) -> None: ...

    def _unmark_waiting(self, seq: int) -> None: ...

    def _await_reply(self, seq: int) -> wire.Reply: ...

    def stats_snapshot(self) -> dict[str, int]: ...


class ServedMachine(MachineView, Protocol):
    """A machine a hub serves over a link: RtMachine (the G474, or the emulator behind its pipe) and AbsentMachine (no device). The
    hub's tick (host/served/rtrun.py RtRunner) reads these besides the view; the simulated
    machines (CMachine, ShadowMachine) are never served, so they need not have them."""

    @property
    def msg(self) -> StatusMsg | None: ...  # the latest STATUS; None before the first

    def holds(self, cfg: int) -> bool: ...  # the G474 holds our CONFIG `cfg` (its crc)

    @property
    def reader_failed(self) -> str | None: ...  # why the link's reader thread died; None while it runs

    def motion_hold(
        self,
    ) -> int | None: ...  # the host-silence hold the G474 says is live (its count); None: none (SC3, #1199)

    def resume_motion(
        self, cone: TiltCone | None = None
    ) -> None: ...  # a new motion's explicit request: the MOTION that ends the hold (no hold: nothing sent; SC3, #1199); `cone`: what it is certified for

    @property
    def link(self) -> AuxLink | None: ...  # the USB link (its `on_aux` hook, the AUX recording's tap); None: no device


DRIFT = 0.005  # a drive's clock off by up to ±0.5 % (bench: +0.35 % on one, controller-g474.md §3)
XTAL = 50e-6  # the G474's crystal: its F5 timer off 800 Hz by up to ±50 ppm (beats the host's)


def machine_clocks(rng, n: int = 6) -> tuple[list, tuple]:
    """A machine's clocks, drawn: each drive's (period, phase) (it serves frames off
    its bus on its own tick, hw/drive.py) and the G474's F5 timer's."""
    drives = [(DRIVE_TICK * (1 + rng.uniform(-DRIFT, DRIFT)), rng.uniform(0, DRIVE_TICK)) for _ in range(n)]
    return drives, (FW_TICK * (1 + rng.uniform(-XTAL, XTAL)), rng.uniform(0, FW_TICK))
