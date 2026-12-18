"""The rtcore machine for a test that runs no daemon: RtMachine's own constructor on a placeholder device the test never opens. open()
is what starts sp2-daemon, so a test that drives the daemon opens its own machine (tests/test_rtclient_e2e.py). #1284."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link.calmodel import IDENTITY, Calib
from host.rtclient.env import Binary
from host.rtclient.machine import RtMachine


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
