"""Which machine the host drives: `--machine sim|real:<device>|emu` (host/server.py, host/realsession.py).

    sim              the simulated machine (default): host/live.py, the pages
    real:<device>    the G474 on a serial/CDC device, e.g. real:/dev/cu.usbmodem1101: host/realmachine.py
    emu              the same real-link code against host/emulator.py's G474 on a pty (a child process: the C firmware over the MuJoCo plant)

`real` is refused unless the machine's calibration is present and valid (host/calib.py: the CAN leg map and
directions, the homing turn counts, the encoders' zero error): without them the host would drive the wrong leg,
or the right one the wrong way. The refusal names the bring-up step that makes the missing part. A file without a sign-off that holds
for its wiring is refused too (host/calsign.py: `host.calcli signoff` by the operator; a placeholder or identity file included; host/calib.py
`require_signed`). `emu` is
wired as the plant is (identity), so it needs no file; the calibration it is driven by is its own (the turns of where it landed).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

from . import calib as calibration
from . import calsign
from .calib import Calib, CalibrationError
from .linkio import WRITE_TIMEOUT, Clock, EventLog, SerialTransport
from .realmachine import RealMachine

EMU_WRITE_TIMEOUT = 0.25  # s: a write to the emulator's pty may wait this long (link trouble beyond)
KINDS = ("sim", "real", "emu")


RIGS = ("platform", "crank-level")  # the served machine's rig: the Stewart platform, or the six crank angles (host/crankrig/)


def rig_kind() -> str:
    """The served rig (env SP2_RIG; `platform` by default). Read once when the server builds its machine: a change needs a restart."""
    r = os.environ.get("SP2_RIG", "platform")
    if r not in RIGS:
        raise ValueError(f"SP2_RIG {r!r}: one of {RIGS}")
    return r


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


def add_real_arguments(ap) -> None:
    ap.add_argument("--scale", type=float, default=1.0, help="link seconds per wall second (emu only; real is 1)")
    ap.add_argument("--log", default=None, help="event log (JSON lines; the raw wire bytes go beside it as <log>.raw.<n>)")


def server_cli(argv) -> tuple[int, str, MachineSpec, float, str | None]:
    """host/server.py's command line: [port] [addr] [--machine SPEC] [--scale S] [--log PATH] -> (port, addr, spec, scale, log);
    SystemExit with usage on a bad one. --scale and --log are for the real/emu bring-up session only."""
    ap = argparse.ArgumentParser(prog="python -m host.server", description="The pages' server (and, with --machine, the real link)")
    ap.add_argument("port", nargs="?", type=int, default=8710)
    ap.add_argument("addr", nargs="?", default="127.0.0.1", help="felix's deploy binds its Tailscale IP")
    add_argument(ap)
    add_real_arguments(ap)
    args = ap.parse_args(argv)
    try:
        spec = parse(args.machine)
    except ValueError as e:
        ap.error(str(e))
    if spec.kind == "sim" and (args.log or args.scale != 1.0):
        ap.error("--log and --scale are for --machine real:<device> or emu")
    return args.port, args.addr, spec, args.scale, args.log


def server_args(argv) -> tuple[int, str, MachineSpec]:
    """(port, addr, spec) of `server_cli`."""
    return server_cli(argv)[:3]


def gate(spec: MachineSpec, path=None, rig: dict | None = None) -> Calib | None:
    """What the machine must have before it starts: the calibration for `real` (MachineRefused if it is absent, unsigned, or made for another
    geometry than `rig`, rig.json's; no stamp is a warning, in the gate's `warnings`), IDENTITY for `emu`, nothing for `sim`."""
    if spec.kind == "sim":
        return None
    if spec.kind == "emu":
        return calibration.IDENTITY
    try:
        p = Path(path) if path else calibration.default_path()
        data = p.read_bytes() if p.is_file() else b""  # one read: the sign-off and the geometry stamp are judged on the same bytes
        calib = calibration.require_signed(calibration.load(p, data=data))  # (no file: load refuses before the bytes are parsed)
        warns = calsign.check_geom(json.loads(data), rig)
    except (CalibrationError, OSError) as e:
        raise MachineRefused(f"refusing to start the real machine ({spec}): {e}") from e
    return replace(calib, gate={**calib.gate, "warnings": (*calib.gate.get("warnings", ()), *warns)}) if warns else calib


def open_machine(spec: MachineSpec, calib: Calib, clock: Clock, log: EventLog | None = None, emu: dict | None = None,
                 link_timeout: float | None = None, adoptable: frozenset[int] = frozenset()):
    """(a RealMachine, opened, and what to close after it: the emulator process if any). `emu`: its launch arguments. `adoptable`: the
    CRCs an unsettled journal operation may have left the G474 holding (rezero.journal_crcs), accepted at the handshake."""
    emulator = None
    device = spec.device
    if spec.kind == "emu":
        from .emulator import launch  # noqa: PLC0415 — the emulator's process loads the simulator, not this one

        emulator = launch(timescale=clock.scale, **(emu or {}))
        device = emulator.device
        calib = emulator.calib  # (identity wiring; the homing turns are where its cranks landed)
    kw = {} if link_timeout is None else {"link_timeout": link_timeout}
    # a real CDC port takes a write at once (WRITE_TIMEOUT: a stuck one is link trouble); the emulator's pty is read by a Python process
    # that steps a plant, on a loaded computer, at a fraction of real time: its pty buffer is small and drains slowly, so it gets a long one
    wt = WRITE_TIMEOUT if spec.kind == "real" else EMU_WRITE_TIMEOUT
    machine = RealMachine(lambda: SerialTransport(device, write_timeout=wt), calib, clock, log, **kw)  # pyright: ignore[reportArgumentType]
    machine.adoptable = adoptable
    try:
        machine.open()
    except Exception:
        if emulator is not None:
            emulator.close()
        raise
    return machine, emulator


def run_real(spec: MachineSpec, scale: float = 1.0, log: str | None = None) -> str | None:
    """The bring-up console on a real or emulated machine (host/realsession.py); None, or a refusal's message (an exit status)."""
    from . import realsession  # noqa: PLC0415 — the host and its models load only for a session

    return realsession.serve(spec, scale, log)
