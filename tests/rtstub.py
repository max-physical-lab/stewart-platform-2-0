"""What an rtcore test needs of the daemon. rt_machine: RtMachine's own constructor on a placeholder device the test never opens (open() is
what starts sp2-daemon, so a test that drives the daemon opens its own machine, tests/test_rtclient_e2e.py; #1284). sp2_daemon_binary: the
daemon a test that does drive it runs (#1455)."""

import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from core import paths
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link.calmodel import IDENTITY, Calib
from host.rtclient.env import Binary, daemon_bin
from host.rtclient.machine import RtMachine


def sp2_daemon_binary() -> Path:
    """The daemon binary: built here with cargo when it is absent. A node without a Rust toolchain fails, with the fix: a skip would
    report a green suite that never ran the rtcore side (#1283)."""
    bin_path = daemon_bin()
    if bin_path.is_file():
        return bin_path
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo")
    if not Path(cargo).is_file():
        pytest.fail(
            "no sp2-daemon binary and no cargo on this node: the rtcore tests cannot run here (#1283). Fix: sh deploy/node-bootstrap.sh "
            "from the jobdesk checkout (installs rustup and the rust-toolchain.toml pin), or rustup toolchain install <channel in "
            "rust-toolchain.toml> --profile minimal -c rustfmt -c clippy"
        )
    manifest = paths.ROOT / "rtcore" / "Cargo.toml"
    subprocess.run(
        [cargo, "build", "--release", "--locked", "--manifest-path", str(manifest), "-p", "sp2-daemon"], check=True
    )
    return daemon_bin()


def rt_machine(
    calib: Calib,
    *,
    clock: Clock | None = None,
    log: EventLog | None = None,
    binary: Path = Path("sp2-daemon"),
) -> RtMachine:
    """RtMachine(device, calib, record, clock=, log=) on the placeholder device (not run here).
    The daemon is named the way SP2_DAEMON_BIN names one (source env), so its record is the path given."""
    return RtMachine("/dev/null", calib, Binary("env", binary, present=binary.is_file()), clock=clock, log=log)


class AuxRtMachine(RtMachine):
    """The rtcore machine with sp2-daemon stood in for at its RPC, for the AUX path (the ESP32-C3 behind the G474): each `aux` RPC's text
    goes to `answer`, which may feed the ESP's lines back (`link.feed`) or raise ValueError, the daemon's refusal as RtMachine's RPC
    raises it. `sent`: every RPC, (cmd, params), in order; any other RPC is refused."""

    def __init__(
        self, answer: Callable[[str], None], *, clock: Clock | None = None, log: EventLog | None = None
    ) -> None:
        super().__init__("/dev/null", IDENTITY, Binary("env", Path("sp2-daemon"), present=False), clock=clock, log=log)
        self.answer = answer
        self.sent: list[tuple[str, dict[str, Any] | None]] = []

    def _call_rpc(self, cmd: str, params: dict[str, Any] | None = None) -> str:
        self.sent.append((cmd, params))
        if cmd != "aux" or params is None:
            raise ValueError(f"{cmd}: not stood in for here (tests/rtstub.py AuxRtMachine)")
        self.answer(str(params["text"]))
        return ""
