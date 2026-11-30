"""Which machine the host drives: `--machine sim|real:<device>|emu` (host/server.py, host/realsession.py).

    sim              the simulated machine (default): host/live.py, the pages
    real:<device>    the G474 on a serial/CDC device, e.g. real:/dev/cu.usbmodem1101: host/realmachine.py
    emu              the same real-link code against host/emulator.py's G474 on a pty (a child process: the C firmware over the MuJoCo plant)

`real` is refused unless the machine's calibration is present and valid (host/calib.py: the CAN leg map and
directions, the homing turn counts, the encoders' zero error): without them the host would drive the wrong leg,
or the right one the wrong way. The refusal names the bring-up step that makes the missing part; a file made for another geometry is
refused too (host/calgeom.py). `emu` is wired as the plant is (identity), so it needs no file; the calibration it is driven by is its own (the turns of where it landed).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from .emu.process import launch  # (the host's side of the emulator's process: nothing of the simulator loads here)
from . import calib as calibration
from . import calgeom
from .calib import Calib, CalibrationError
from .linkio import REAL_WRITE_TIMEOUT, Clock, EventLog, SerialTransport
from .opening import Opening
from .realmachine import RealMachine

USB_MODEM_GLOB = "/dev/cu.usbmodem*"  # the G474's (or the bridge's) USB CDC port on macOS: the one place that names it (19 §13-D)


def usb_modems() -> list[str]:
    """The USB modem ports now, sorted (a bench tool picks its port from these; the host's real machine names its port itself)."""
    import glob

    return sorted(glob.glob(USB_MODEM_GLOB))


EMU_WRITE_TIMEOUT = 0.25  # s: a write to the emulator's pty may wait this long (link trouble beyond)
EMU_LINK_TIMEOUT = 0.4  # link s without a STATUS before the emulated link is lost (the real G474's: linkcore LINK_TIMEOUT, 50 ms). The
# emulator steps MuJoCo in Python: flat out it ran 0.37 plant s per wall s on oscar (73 % in the stepper) for the 0.25 a test's clock asks,
# and 0.14 once a script's certify worker took a core: it fell behind, and 50 ms of silence declared its pace a lost link (the hub's
# scripts never ran). 0.4 is what every emulated session's tests had passed by hand.
EMU_LAG = 0.15  # link s more than the board the emulator may take to apply a TARGET (linkcore's deaf check: stall and window). A packet goes
# to its firmware at the plant s it came in (host/emulator.py), and a STATUS says what was applied by its own plant s: an emulator behind its
# clock (a stalled loop, a loaded core: ~130 ms of wall at 0.25) read as a G474 that applied none of 26 TARGETs, a deaf one, while idle.
# Deafness is still caught before the G474's own 250 ms (DEAF_STALL + EMU_LAG = 0.19 s).
KINDS = ("sim", "real", "emu")


RIGS = ("platform", "crank-level")  # the served machine's rig: the Stewart platform, or the six crank angles (host/)


def rig_kind() -> str:
    """The served rig (env SP2_RIG; `platform` by default). Read once when the server builds its machine: a change needs a restart."""
    r = os.environ.get("SP2_RIG", "platform")
    if r not in RIGS:
        raise ValueError(f"SP2_RIG {r!r}: one of {RIGS}")
    return r


class MachineRefused(RuntimeError):
    """The chosen machine cannot be started; the message says why and what to do."""


class NoDevice(MachineRefused):
    """`real:sn:<serial>` names a G474 that is not plugged in now (the hub stays up and retries: the pill says `no device`, 13 §A7)."""


@dataclass(frozen=True)
class MachineSpec:
    kind: str = "sim"
    device: str | None = None  # the port, as the spec gave it (real:<device>) or as resolved from `serial`
    serial: str | None = None  # the G474's USB serial number (real:sn:<serial>): the port is found at open, wherever the USB put it

    def __str__(self) -> str:
        if self.serial is not None:
            return f"{self.kind}:sn:{self.serial}"
        return self.kind if self.device is None else f"{self.kind}:{self.device}"


def parse(text: str | None) -> MachineSpec:
    """`sim`, `emu`, `real:<device>` or `real:sn:<serial>`; ValueError otherwise."""
    text = (text or "sim").strip()
    kind, _, device = text.partition(":")
    if kind not in KINDS:
        raise ValueError(f"--machine {text!r}: one of sim, emu, real:<device>, real:sn:<serial> (e.g. real:/dev/cu.usbmodem1101)")
    if kind == "real" and device.startswith("sn:"):
        serial = device[3:]
        if not serial:
            raise ValueError("--machine real:sn: needs the USB serial number, real:sn:<serial>")
        return MachineSpec(kind, None, serial)
    if kind == "real" and not device:
        raise ValueError("--machine real: needs the device, real:<device> (e.g. real:/dev/cu.usbmodem1101)")
    if kind != "real" and device:
        raise ValueError(f"--machine {kind}: takes no device (only real:<device> does)")
    return MachineSpec(kind, device or None)


def resolve(spec: MachineSpec, ports=None) -> MachineSpec:
    """The spec with its port: a `real:sn:<serial>` is looked up among the USB serial ports now (`ports`: an iterable of list_ports entries, for
    tests). NoDevice when none carries that serial. Any other spec is returned as it is."""
    if spec.serial is None:
        return spec
    if ports is None:
        from serial.tools import list_ports  # the port list is a system call: read where it is needed

        ports = list_ports.comports()
    for p in ports:
        if p.serial_number == spec.serial:
            return MachineSpec(spec.kind, p.device, spec.serial)
    raise NoDevice(f"no USB device with serial {spec.serial!r} is plugged in: connect the G474, or serve it by port (real:<device>)")


def add_argument(ap) -> None:
    ap.add_argument("--machine", default="sim", metavar="sim|real:<device>|emu",
                    help="the machine to drive (default sim); real needs a valid calibration (host/calib.py)")


def add_real_arguments(ap) -> None:
    ap.add_argument("--scale", type=float, default=1.0, help="link seconds per wall second (emu only; real is 1)")
    ap.add_argument("--log", default=None, help="event log (JSON lines; the raw wire bytes go beside it as <log>.raw.<n>)")
    ap.add_argument("--ball", default="golf", help="the emulator's ball, and Balance's (emu only: a real one is what lies on the plate)")
    ap.add_argument("--booted", action="store_true", help="the emulator on at pose 0, not cold on its stops (emu only)")


def server_cli(argv) -> tuple[int, str, MachineSpec, Opening]:
    """host/server.py's command line: [port] [addr] [--machine SPEC] [--scale S] [--log PATH] [--ball B] [--booted] [--camera C] ->
    (port, addr, spec, how its session is opened: host/opening.py); SystemExit with usage on a bad one. --scale, --log, --ball and --booted
    are for the real/emu session only. --camera: the simulated machine's (sim | usb:<i> | video:<f> | camd[:<sock>]: vision/cli.py,
    default sim) or the machine's (host/realsensor.py: none | emu | emu-marks | usb:<i> | video:<f>, default none)."""
    ap = argparse.ArgumentParser(prog="python -m host.server", description="The pages' server (and, with --machine, the real link)")
    ap.add_argument("port", nargs="?", type=int, default=8710)
    ap.add_argument("addr", nargs="?", default="127.0.0.1", help="felix's deploy binds its Tailscale IP")
    add_argument(ap)
    add_real_arguments(ap)
    ap.add_argument("--camera", default=None, help="where the ball is seen from (see above)")
    args = ap.parse_args(argv)
    try:
        spec = parse(args.machine)
    except ValueError as e:
        ap.error(str(e))
    if spec.kind == "sim" and (args.log or args.scale != 1.0 or args.ball != "golf" or args.booted):
        ap.error("--log, --scale, --ball and --booted are for --machine real:<device> or emu")
    if spec.kind == "real" and (args.ball != "golf" or args.booted):
        ap.error("--ball and --booted are the emulator's (--machine emu)")
    camera = args.camera or ("sim" if spec.kind == "sim" else "none")
    return args.port, args.addr, spec, Opening(args.scale, args.log, args.ball, args.booted, camera)


def server_args(argv) -> tuple[int, str, MachineSpec]:
    """(port, addr, spec) of `server_cli`."""
    return server_cli(argv)[:3]


def gate(spec: MachineSpec, path=None, rig: dict | None = None) -> Calib | None:
    """What the machine must have before it starts: the calibration for `real` (MachineRefused if it is absent, invalid, or made for another
    geometry than `rig`, rig.json's; no stamp is a warning, in its `warnings`), IDENTITY for `emu`, nothing for `sim`."""
    if spec.kind == "sim":
        return None
    if spec.kind == "emu":
        return calibration.IDENTITY
    try:
        p = Path(path) if path else calibration.default_path()
        data = p.read_bytes() if p.is_file() else b""  # one read: the calibration and its geometry stamp are judged on the same bytes
        calib = calibration.load(p, data=data)  # (no file: load refuses before the bytes are parsed)
        warns = calgeom.check_geom(json.loads(data), rig)
    except (CalibrationError, OSError) as e:
        raise MachineRefused(f"refusing to start the real machine ({spec}): {e}") from e
    return replace(calib, warnings=(*calib.warnings, *warns)) if warns else calib


def open_machine(spec: MachineSpec, calib: Calib, clock: Clock, log: EventLog | None = None, emu: dict | None = None,
                 link_timeout: float | None = None, adoptable: frozenset[int] = frozenset()):
    """(a RealMachine, opened, and what to close after it: the emulator process if any). `emu`: its launch arguments. `adoptable`: the
    CRCs an unsettled journal operation may have left the G474 holding (rezero.journal_crcs), accepted at the handshake."""
    emulator = None
    device = spec.device
    if spec.kind == "emu":
        emulator = launch(timescale=clock.scale, clock=clock.path, **(emu or {}))
        device = emulator.device
        calib = emulator.calib  # (identity wiring; the homing turns are where its cranks landed)
    if link_timeout is None and spec.kind == "emu":
        link_timeout = EMU_LINK_TIMEOUT
    kw = {} if link_timeout is None else {"link_timeout": link_timeout}
    if spec.kind == "emu":
        kw["lag"] = EMU_LAG
    # a real CDC port takes a write at once (REAL_WRITE_TIMEOUT: a stuck one is link trouble, past the silence budget); the emulator's pty is read by a Python process
    # that steps a plant, on a loaded computer, at a fraction of real time: its pty buffer is small and drains slowly, so it gets a long one
    wt = REAL_WRITE_TIMEOUT if spec.kind == "real" else EMU_WRITE_TIMEOUT  # the real port's budget, derived in host/linkio.py (X43)
    machine = RealMachine(lambda: SerialTransport(device, write_timeout=wt), calib, clock, log, **kw)  # pyright: ignore[reportArgumentType]
    machine.adoptable = adoptable
    try:
        machine.open()
    except Exception:
        if emulator is not None:
            emulator.close()
        raise
    return machine, emulator
