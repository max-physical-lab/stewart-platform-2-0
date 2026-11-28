"""The machine behind the host's USB link, as the host sees it.

The PC (host/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (web/kin q[0], MJCF A qpos;
                     0 at pose 0)
    machine -> host  status(): each drive's last encoder read (crank angle,
                     with its own time); rates are the host's to estimate
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_zero), the leg's sign; speed, acc fixed) and polls the
encoder positions (0x31; 2/3 of the READ_HZ read slots per drive, flags in
the rest: host/fwreads.py), staggered (controller-g474.md
§3, §5: F5 800 Hz + reads 100 Hz per drive fill a drive's tick budget;
lessons A7: estimate rates from each encoder's own timestamps).

Power (`power(action)`: enable, release, stop, clear) and the machine's
state come with the status: the firmware's states (host/firmware.py), each
drive's, and the fault if any. The host sends crank angles every tick
whatever the state; the firmware acts on them only while on.

SimMachine is that firmware (host/firmware.py G474) over the MuJoCo plant
(balance/plant.py); the STM32 is the other implementation, behind the same
calls. What the host cannot know is the machine's: `zero`, an encoder zero
error per leg (the crank sits at q + zero when its encoder reads q), set
from a mis-leveled pose 0 by `level` (a booted machine); a cold one's is
its calibration's (`calibrate(zero=…)`). The drives' load (`take_load`) is a simulator's view
the real machine has no read for: diagnostics beside the interface, not in it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

import numpy as np

from balance.kin import CrankIK

from balance.drive import TICK as DRIVE_TICK
from balance.servo import F5_RPM_MAX, RPM_MAX

from .firmware import TICK as FW_TICK
from .firmware import G474, Calibration
from .fwboot import SILENCE, STALL_ERR, STALL_TIME
from .usb import Link

if TYPE_CHECKING:  # (annotations only: the machine's interface does not need the MuJoCo plant to be imported)
    from balance.plant import Plant

READ_HZ = 100.0  # read slots per drive (controller-g474.md §3): 0x31 in 2/3 of them
SPEED_RPM = F5_RPM_MAX  # F5 speed field default: above every speed the host plans for
# RPM_MAX (balance/servo.py): the host's default motor-speed cap (wired's F5 speed), re-exported for host/
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


@dataclass(frozen=True)
class Status:
    t: np.ndarray  # s, when each drive's encoder was read: G474 time (its TIM's; host/clocksync.py maps it)
    q: np.ndarray  # crank angles, rad (what the encoders say)
    state: str = "on"  # the firmware's (host/firmware.py STATES)
    drives: tuple = ()  # each drive's: on, off, tripped, clearing
    fault: str | None = None
    clearable: bool = False  # a clear would take (stall trips only, or legs left tripped while off)
    now: float = math.nan  # G474 s when it went out
    off: float = math.nan  # G474 s − host tag: its least offset of the host's frames (host/fwplay.py; NaN: none yet)


class Machine(Protocol):
    def send(self, q: np.ndarray, t: float | None = None) -> None: ...

    def status(self) -> Status: ...

    def power(self, action: str) -> None: ...

    has_firmware: bool  # True: a G474 answers (its health() frames are the machine's); the simulation has none

    def health(self) -> list: ...  # [(host s, wire.HealthMsg)] the G474's diagnostic frames, oldest first


class SimMachine:
    """The G474 firmware over the plant: crank angles in, F5 frames out,
    encoders polled. A powered plant is a booted machine, on at pose 0 (its
    encoders off by `zero`); an unpowered one boots from `cal`, the factory
    calibration it keeps (host/firmware.py Calibration: `calibrate`), with
    the drives off: nothing of the plant's state reaches it but its frames."""

    def __init__(self, plant: Plant, speed: float = SPEED_RPM, acc: int = ACC, read_hz: float = READ_HZ,
                 cal: Calibration | None = None, zero=None, tim=None, **delivery):
        self.plant = plant
        self.zero = np.zeros(plant.n) if zero is None else np.array(zero, float)  # hidden from the host
        cold = not any(dv.enabled for dv in plant.drives)
        if cold != (cal is not None):
            raise ValueError("a cold machine boots from its factory calibration (cal), a booted one has none")
        if cold and zero is not None:
            raise ValueError("a cold machine's zero error is its calibration's: calibrate(zero=…)")
        if not cold:  # booted before this began: its drives hold what that boot set (0x9D in flash, 0x98)
            for dv in plant.drives:
                dv.stall_err, dv.stall_time, dv.silence = STALL_ERR, STALL_TIME, SILENCE
        self.fw = G474(plant, cal, speed, acc, read_hz, origin=-self.zero, **({"tim": tim} if tim else {}),
                       **delivery)  # delivery, shape, pattern: host/fwsend.py

    @property
    def t(self) -> float:
        return self.plant.t

    def level(self, roll: float, pitch: float, extra=None, z: float = 0.0) -> None:
        """Mis-level pose 0 by (roll, pitch) deg (and `z` mm off in height): the encoders' zeros at that pose (a booted
        machine); `extra` (crank rad) each drive's own zero error on top (a homing residual: not a tilt)."""
        p = self.plant
        zero = CrankIK(p.rig).solve([0, 0, z, roll, pitch, 0], p.q0) - p.q0
        self.set_zero(zero if extra is None else zero + np.asarray(extra, float))

    def set_zero(self, zero) -> None:
        """The encoders' zero error (crank rad, one a leg) as `zero` (a booted machine): any 6-vector, not just a tilt's."""
        p, fw = self.plant, self.fw
        zero = np.asarray(zero, float)
        fw.c += self.zero - zero
        self.zero = zero
        fw.t_read[:] = p.t - 1.0  # read again now, as if long ago (no rate from the jump)
        fw._read(np.ones(p.n, bool), reg="pos")
        fw.qd[:] = 0
        fw.target = fw.N * (fw.q - fw.c)
        fw._rewake()

    def send(self, q, t: float | None = None) -> None:
        """Crank angles for host time t (s: the USB frame's tag; the G474 plays them out at their time)."""
        self.fw.usb(q, t)

    def power(self, action: str) -> None:
        self.fw.power(action)

    def fields(self) -> tuple:
        """Status's fields of the firmware's Python (state, drives, fault, clearable): host/usbring.py's."""
        fw = self.fw
        tripped = "tripped" in fw.drives
        clearable = tripped and (fw.state == "off" or fw.state == "fault" and fw.trip_only)
        return fw.state, tuple(fw.drives), fw.fault, clearable

    has_firmware = False  # the simulation has no G474

    def health(self) -> list:
        return []

    def status(self) -> Status:
        fw = self.fw
        state, drives, fault, clearable = self.fields()
        return Status(fw._local(fw.t_read), fw.q.copy(), state, drives, fault, clearable, fw._local(self.plant.t), fw.play.off)

    def take_load(self) -> np.ndarray:
        """Sim diagnostics: each drive's peak load since the last call (balance/plant.py)."""
        return self.plant.take_load()

    def step(self) -> None:
        self.fw.step()

    def pre_step(self) -> None:
        """`step` before its plant step (host/runner.py: the plant's run takes the step)."""
        self.fw.pre_step()

    def post_step(self) -> None:
        self.fw.post_step()

    def idle_until(self) -> tuple:
        """host/firmware.py G474.idle_until; then idled(wake)."""
        return self.fw.idle_until()

    def idled(self, wake: float) -> None:
        self.fw.idled(wake)


def calibrate(plant: Plant, land, zero=None) -> Calibration:
    """The factory calibration (controller-g474.md §6 step 3), done once per
    machine and kept by its G474: each drive's 0x35 with the platform held
    at pose 0 (`plant` there, before it falls; the fixture off by the
    encoder zero error `zero`, crank rad) and the crank angles `land` the
    factory read off a fall onto the stops. A later fall that lands more
    than half a motor turn (11° of crank) from it boots a wrong origin."""
    zero = np.zeros(plant.n) if zero is None else np.asarray(zero, float)
    if np.abs(plant.cranks()[0] - plant.q0).max() > 1e-9:
        raise ValueError("calibrate: the platform is not at pose 0")
    return Calibration(np.array([dv.read_abs() for dv in plant.drives]) + plant.ratio * zero, np.asarray(land, float))


DRIFT = 0.005  # a drive's clock off by up to ±0.5 % (bench: +0.35 % on one, controller-g474.md §3)
XTAL = 50e-6  # the G474's crystal: its F5 timer off 800 Hz by up to ±50 ppm (beats the host's)


def machine_clocks(rng, n: int = 6) -> tuple[list, tuple]:
    """A machine's clocks, drawn: each drive's (period, phase) (it serves frames off
    its bus on its own tick, balance/drive.py) and the G474's F5 timer's."""
    drives = [(DRIVE_TICK * (1 + rng.uniform(-DRIFT, DRIFT)), rng.uniform(0, DRIVE_TICK)) for _ in range(n)]
    return drives, (FW_TICK * (1 + rng.uniform(-XTAL, XTAL)), rng.uniform(0, FW_TICK))


def wired(plant: Plant, tim, rng, **fw) -> tuple[SimMachine, Link]:
    """The live machine around `plant` (its drives on clocks from machine_clocks):
    the G474 on its F5 timer `tim`, the F5 speed at the host's cap (`fw`:
    SimMachine's other arguments, or another speed), and its USB link to the PC
    (host/usb.py), drawn from `rng` — the one wiring of host/live.py, mech.sim's
    runs, host/delivery.py and the balance lag's fit (balance/loop.py fit_lag)."""
    machine = SimMachine(plant, **{"speed": RPM_MAX, **fw}, tim=tim)
    return machine, Link(np.random.default_rng(rng.integers(2**63)), (tim[0], plant.t + tim[1]), machine.status())
