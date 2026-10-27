"""Which machine the host drives: `--machine sim|real:<device>|emu` (host/server.py, host/realsession.py).

    sim              the simulated machine (default): host/live.py, the pages
    real:<device>    the G474 on a serial/CDC device, e.g. real:/dev/cu.usbmodem1101: host/realmachine.py
    emu              the same real-link code against host/emulator.py's G474 on a pty (a child process)

`real` is refused unless the machine's calibration is present and valid (host/calib.py: the CAN leg map and
directions, the homing turn counts, the encoders' zero error): without them the host would drive the wrong leg,
or the right one the wrong way. The refusal names the bring-up step that makes the missing part. `emu` is wired as
the plant is (identity), so it needs none; it uses calib.IDENTITY.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from . import calib as calibration
from .calib import Calib, CalibrationError
from .linkio import Clock, EventLog, SerialTransport
from .realmachine import RealMachine

KINDS = ("sim", "real", "emu")


class MachineRefused(RuntimeError):
    """The chosen machine cannot be started; the message says why and what to do."""


@dataclass(frozen=True)
class MachineSpec:
    kind: str = "sim"
    device: str | None = None

    def __str__(self) -> str:
        return self.kind if self.device is None else f"{self.kind}:{self.device}"


def parse(text: str | None) -> MachineSpec:
    """`sim`, `emu` or `real:<device>`; ValueError otherwise."""
    text = (text or "sim").strip()
    kind, _, device = text.partition(":")
    if kind not in KINDS:
        raise ValueError(f"--machine {text!r}: one of sim, emu, real:<device> (e.g. real:/dev/cu.usbmodem1101)")
    if kind == "real" and not device:
        raise ValueError("--machine real: needs the device, real:<device> (e.g. real:/dev/cu.usbmodem1101)")
    if kind != "real" and device:
        raise ValueError(f"--machine {kind}: takes no device (only real:<device> does)")
    return MachineSpec(kind, device or None)


def add_argument(ap) -> None:
    ap.add_argument("--machine", default="sim", metavar="sim|real:<device>|emu",
                    help="the machine to drive (default sim); real needs a valid calibration (host/calib.py)")


def server_args(argv) -> tuple[int, str, MachineSpec]:
    """host/server.py's command line: [port] [addr] [--machine SPEC] -> (port, addr, spec); SystemExit with usage on a bad one."""
    ap = argparse.ArgumentParser(prog="python -m host.server", description="The pages' server (and, with --machine, the real link)")
    ap.add_argument("port", nargs="?", type=int, default=8710)
    ap.add_argument("addr", nargs="?", default="127.0.0.1", help="felix's deploy binds its Tailscale IP")
    add_argument(ap)
    args = ap.parse_args(argv)
    try:
        return args.port, args.addr, parse(args.machine)
    except ValueError as e:
        ap.error(str(e))


def gate(spec: MachineSpec, path=None) -> Calib | None:
    """What the machine must have before it starts: the calibration for `real` (MachineRefused if it is absent or
    invalid), IDENTITY for `emu`, nothing for `sim`."""
    if spec.kind == "sim":
        return None
    if spec.kind == "emu":
        return calibration.IDENTITY
    try:
        return calibration.load(path)
    except CalibrationError as e:
        raise MachineRefused(f"refusing to start the real machine ({spec}): {e}") from e


def open_machine(spec: MachineSpec, calib: Calib, clock: Clock, log: EventLog | None = None, emu: dict | None = None,
                 link_timeout: float | None = None):
    """(a RealMachine, opened, and what to close after it: the emulator process if any). `emu`: its launch arguments."""
    emulator = None
    device = spec.device
    if spec.kind == "emu":
        from .emulator import launch  # noqa: PLC0415 — the emulator's process loads the simulator, not this one

        emulator = launch(timescale=clock.scale, **(emu or {}))
        device = emulator.device
    kw = {} if link_timeout is None else {"link_timeout": link_timeout}
    machine = RealMachine(lambda: SerialTransport(device), calib, clock, log, **kw)  # pyright: ignore[reportArgumentType]
    try:
        machine.open()
    except Exception:
        if emulator is not None:
            emulator.close()
        raise
    return machine, emulator


def run_real(spec: MachineSpec, scale: float = 1.0) -> str | None:
    """The bring-up console on a real or emulated machine (host/realsession.py); None, or a refusal's message (an exit status)."""
    from . import realsession  # noqa: PLC0415 — the host and its models load only for a session

    return realsession.serve(spec, scale)
