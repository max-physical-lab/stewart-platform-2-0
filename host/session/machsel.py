"""Which machine the host drives: `--machine emu|real:<device>` (host/server.py, host/served/realsession.py).

    emu              the simulated machine (default): the real-link code against host/emu/emulator.py's G474 on a pty (a child process: the
                     C firmware over the MuJoCo plant)
    real:<device>    the G474 on a serial/CDC device, e.g. real:/dev/cu.usbmodem1101: host/machine/realmachine.py

`real` is refused unless the machine's calibration is present and valid (host/link/calmodel.py: the CAN leg map and
directions, the homing turn counts, the encoders' zero error): without them the host would drive the wrong leg,
or the right one the wrong way. The refusal names the bring-up step that makes the missing part; a file made for another geometry is
refused too (host/link/calgeom.py). `emu` is wired as the plant is (identity), so it needs no file; the calibration it is driven by is its own (the turns of where it landed).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from core import paths
from host.base.rigdata import CRANK, PLATFORM
from host.safety import continuity as cont
from host.safety.ladder import STAGES
from hw.ball import BALLS, BENCH
from host.emu.process import launch  # (the host's side of the emulator's process: nothing of the simulator loads here)
from host.cal import calib as calibration
from host.link import calmodel
from host.link import calgeom
from host.link.calmodel import Calib, CalibrationError
from host.link.linkio import EMU_LOCK_WAIT, EMU_WRITE_TIMEOUT, REAL_WRITE_TIMEOUT, SerialTransport
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.rules.opening import Opening
from host.machine.realmachine import RealMachine
from host.rtclient import env as rtenv
from host.rtclient.machine import RtMachine

EMU_LINK_TIMEOUT = (
    0.4  # link s without a STATUS before the emulated link is lost (the real G474's: linkcore LINK_TIMEOUT, 50 ms). The
)
# emulator steps MuJoCo in Python: flat out it ran 0.37 plant s per wall s on oscar (73 % in the stepper) for the 0.25 a test's clock asks,
# and 0.14 once a script's certify worker took a core: it fell behind, and 50 ms of silence declared its pace a lost link (the hub's
# scripts never ran). 0.4 is what every emulated session's tests had passed by hand.
KINDS = ("real", "emu")


RIGS = (PLATFORM, CRANK)  # the served machine's rig: the Stewart platform, or the six crank angles (host/)


def rig_kind() -> str:
    """The served rig (env SP2_RIG; `platform` by default). Read once when the server builds its machine: a change needs a restart."""
    r = os.environ.get("SP2_RIG", PLATFORM)
    if r not in RIGS:
        raise ValueError(f"SP2_RIG {r!r}: one of {RIGS}")
    return r


class MachineRefused(RuntimeError):
    """The chosen machine cannot be started; the message says why and what to do."""


class NoDevice(MachineRefused):
    """`real:sn:<serial>` names a G474 that is not plugged in now (the hub stays up and retries: the pill says `no device`)."""


@dataclass(frozen=True)
class MachineSpec:
    kind: str = "emu"
    device: str | None = None  # the port, as the spec gave it (real:<device>) or as resolved from `serial`
    serial: str | None = (
        None  # the G474's USB serial number (real:sn:<serial>): the port is found at open, wherever the USB put it
    )

    def __str__(self) -> str:
        if self.serial is not None:
            return f"{self.kind}:sn:{self.serial}"
        return self.kind if self.device is None else f"{self.kind}:{self.device}"


def parse(text: str | None) -> MachineSpec:
    """`emu`, `real:<device>` or `real:sn:<serial>`; ValueError otherwise."""
    text = (text or "emu").strip()
    kind, _, device = text.partition(":")
    if kind not in KINDS:
        raise ValueError(
            f"--machine {text!r}: one of emu, real:<device>, real:sn:<serial> (e.g. real:/dev/cu.usbmodem1101)"
        )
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
    raise NoDevice(
        f"no USB device with serial {spec.serial!r} is plugged in: connect the G474, or serve it by port (real:<device>)"
    )


def add_argument(ap) -> None:
    ap.add_argument(
        "--machine",
        default="emu",
        metavar="emu|real:<device>",
        help="the machine to drive (default emu: the simulated one); real needs a valid calibration (host/link/calmodel.py)",
    )


def _ball_spec(text: str) -> str:
    """argparse's type for a ball spec: the text itself once hw/ballsample.py resolves it."""
    from hw.ballsample import resolve  # lazy: argparse's usage must not load numpy for --help

    try:
        resolve(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
    return text


def add_real_arguments(ap) -> None:
    ap.add_argument("--scale", type=float, default=1.0, help="link seconds per wall second (emu only; real is 1)")
    ap.add_argument(
        "--log", default=None, help="event log (JSON lines; the raw wire bytes go beside it as <log>.raw.<n>)"
    )
    ap.add_argument(
        "--ball",
        default=BENCH,
        choices=sorted(BALLS),
        help="Balance's ball: the emulator's, or the one laid on the real plate",
    )
    ap.add_argument(
        "--truth-ball",
        default=None,
        type=_ball_spec,
        metavar="SPEC",
        help="the emulator's physical ball when the host should not know it (emu only): rand:<seed> or <name>:field=value[,..] (hw/ballsample.py); --ball stays what the host believes",
    )
    ap.add_argument("--booted", action="store_true", help="the emulator on at pose 0, not cold on its stops (emu only)")
    ap.add_argument(
        "--powered",
        action="store_true",
        help="the emulator's motor supply on from its launch, the drives cold (emu only; default: off, #511)",
    )


def server_cli(argv) -> tuple[int, str, MachineSpec, Opening]:
    """host/server.py's command line: [port] [addr] [--machine SPEC] [--scale S] [--log PATH] [--ball B] [--booted] [--powered] [--camera C] [--stage-max S] [--zeros-doubted REASON] ->
    (port, addr, spec, how its session is opened: host/rules/opening.py); SystemExit with usage on a bad one. --booted and --powered are the
    emulator's. --camera: the machine's (host/served/realsensor.py: none | emu | emu-marks | usb:<i> | video:<f>, default none).
    --stage-max: the furthest ladder stage (host/safety/ladder.py STAGES) this deploy opens, default none (host/session/modegate.py refuses every stage mode)."""
    ap = argparse.ArgumentParser(
        prog="python -m host.server", description="The pages' server (and, with --machine, the real link)"
    )
    ap.add_argument("port", nargs="?", type=int, default=paths.port("dev"))
    ap.add_argument("addr", nargs="?", default="127.0.0.1", help="felix's deploy binds its Tailscale IP")
    add_argument(ap)
    add_real_arguments(ap)
    ap.add_argument("--camera", default=None, help="where the ball is seen from (see above)")
    ap.add_argument(
        "--stage-max",
        default=None,
        choices=sorted(STAGES),
        help="the furthest ladder stage this deploy opens (default none: only the S0 modes run)",
    )
    ap.add_argument(
        "--zeros-doubted",
        default=None,
        metavar="REASON",
        help="(the eval hook, --machine emu only) the emulated machine's zeros injected-doubted at its launch with this detail (calrun.zeros.inject): Enable is refused",
    )
    args = ap.parse_args(argv)
    try:
        spec = parse(args.machine)
    except ValueError as e:
        ap.error(str(e))
    if spec.kind == "real" and args.truth_ball:
        ap.error("--truth-ball is the emulator's (--machine emu)")
    if spec.kind == "real" and (args.booted or args.powered):
        ap.error("--booted and --powered are the emulator's (--machine emu)")
    if spec.kind == "real" and args.zeros_doubted is not None:
        ap.error("--zeros-doubted is the emulator's (--machine emu)")
    return (
        args.port,
        args.addr,
        spec,
        Opening(
            args.scale,
            args.log,
            args.ball,
            args.booted,
            args.camera or "none",
            args.stage_max,
            args.powered,
            args.truth_ball,
            args.zeros_doubted,
        ),
    )


def gate(spec: MachineSpec, path=None, rig: dict | None = None) -> Calib | None:
    """What the machine must have before it starts: the calibration for `real` (MachineRefused if it is absent, invalid, or made for another
    geometry than `rig`, rig JSON's; no stamp is a warning, in its `warnings`), IDENTITY for `emu`."""
    if spec.kind == "emu":
        return calmodel.IDENTITY
    try:
        p = Path(path) if path else calibration.default_path()
        data = (
            p.read_bytes() if p.is_file() else b""
        )  # one read: the calibration and its geometry stamp are judged on the same bytes
        calib = calibration.load(p, data=data)  # (no file: load refuses before the bytes are parsed)
        warns = calgeom.check_geom(json.loads(data), rig)
    except (CalibrationError, OSError) as e:
        raise MachineRefused(f"refusing to start the real machine ({spec}): {e}") from e
    return replace(calib, warnings=(*calib.warnings, *warns)) if warns else calib


def open_machine(
    spec: MachineSpec,
    calib: Calib,
    clock: Clock,
    log: EventLog | None = None,
    emu: dict | None = None,
    link_timeout: float | None = None,
    adoptable: frozenset[int] = frozenset(),
):
    """(a RealMachine, opened, and what to close after it: the emulator process if any). `emu`: its launch arguments. `adoptable`: the
    CRCs an unsettled journal operation may have left the G474 holding (host/calrun/reconcile.py journal_crcs), accepted at the handshake."""
    emulator = None
    device = spec.device
    if spec.kind == "emu":
        emulator = launch(timescale=clock.scale, clock=clock.path, **(emu or {}))
        device = emulator.device
        calib = emulator.calib  # (identity wiring; the homing turns are where its cranks landed)
    try:  # (from the launch on: a machine that cannot be built or opened leaves no emulator process behind)
        return _open_link(spec, calib, clock, log, device, link_timeout, adoptable), emulator
    except BaseException:
        if emulator is not None:
            emulator.close()
        raise


def require_rtcore() -> None:
    """A REAL machine runs on the rtcore daemon or does not start (#1346 A2, #1429): the one gate for a REAL open. realbuild.build calls it
    first (fail-fast: a refused start opens nothing), and _open_link calls it before any machine is built, so the relink (Session.opened)
    cannot fall through to the Python RealMachine. The runner decision and the refusal's wording live in env.py (rtenv.real_refusal)."""
    why = rtenv.real_refusal()
    if why is not None:
        raise MachineRefused(why)


def _open_link(
    spec: MachineSpec,
    calib: Calib,
    clock: Clock,
    log: EventLog | None,
    device: str | None,
    link_timeout: float | None,
    adoptable: frozenset[int],
):
    if spec.kind == "real":
        require_rtcore()  # every REAL open, start and relink alike, passes here: no REAL spec reaches RealMachine on another runner (#1429)
        # fail closed (#1565): the daemon checks the G474's firmware only against an expected fw it is given, and skips the check when it gets none.
        # A REAL calibration without meta.fw would therefore connect to any firmware; refuse it here, before any link is built, for every REAL open.
        if calib.expected_fw is None:
            raise MachineRefused(
                "refusing to open the real machine: the calibration has no meta.fw, so the G474's firmware would not be checked. "
                "Pin it to the flashed image (uv run python -m host.cal.fwpin <FW_ID> <image>) or re-make the calibration"
            )
    if link_timeout is None and spec.kind == "emu":
        link_timeout = EMU_LINK_TIMEOUT
    if rtenv.enabled(spec.kind):
        if device is None:
            raise MachineRefused(f"rtcore requires a concrete serial device for {spec}")
        if spec.kind == "real" and (log is None or log.raw_base is None):
            # the daemon writes the raw link log under the event log's path (`--raw-base`, conn.py): no path, no raw log, and nothing would say so
            raise MachineRefused(
                f"refusing to start the real machine ({spec}) without its raw link log: the daemon writes it beside the event log "
                "(<log>.raw.<n>) and this session has no event-log path. Start the hub with --log PATH (deploy/hooks/launch.sh passes one)"
            )
        found = rtenv.binary()  # the daemon this machine launches; its status reports this record (#1383)
        rt_machine = RtMachine(device, calib, found, clock, log, link_timeout=link_timeout)
        rt_machine.adoptable = adoptable
        if spec.kind == "real":
            lp = cont.read_last_pose(
                str(paths.state_dir() / "last_pose.json"),
                {"sign": list(calib.sign), "turns": list(calib.turns), "cal_rev": calib.rev},
            )
            if lp is not None:
                rt_machine.boot_ref = lambda _c, q=lp.q: q
        rt_machine.open()
        return rt_machine
    kw = {} if link_timeout is None else {"link_timeout": link_timeout}
    # a real CDC port takes a write at once (REAL_WRITE_TIMEOUT: a stuck one is link trouble, past the silence budget, linkio.py X43). The emulator's
    # pty is read by a Python process at a fraction of real time: its write and its lock wait may last as long as the emulator may be silent before
    # the link is lost (EMU_WRITE_TIMEOUT, EMU_LOCK_WAIT), so a power command is never refused on the emulator for a busy lock.
    wt = REAL_WRITE_TIMEOUT if spec.kind == "real" else EMU_WRITE_TIMEOUT
    machine = RealMachine(lambda: SerialTransport(device, write_timeout=wt), calib, clock, log, **kw)  # pyright: ignore[reportArgumentType]  # the spec's port is Optional; a serial spec gets its port from the lookup before open
    if spec.kind == "emu":
        machine.lock_wait = EMU_LOCK_WAIT
    machine.adoptable = adoptable
    machine.open()
    return machine
