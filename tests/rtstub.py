"""The rtcore machine for a test that runs no daemon: RtMachine's own constructor on a placeholder device the test never opens. open()
is what starts sp2-daemon, so a test that drives the daemon opens its own machine (tests/test_rtclient_e2e.py). #1284."""

from pathlib import Path

from host.base.clock import Clock
from host.link.calmodel import Calib
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine


def rt_machine(
    calib: Calib,
    *,
    clock: Clock | None = None,
    log: EventLog | None = None,
    binary: Path = Path("sp2-daemon"),
) -> RtMachine:
    """RtMachine(device, calib, binary, clock=, log=) with the placeholder device and the daemon's name as the default binary (not run here)."""
    return RtMachine("/dev/null", calib, binary, clock=clock, log=log)
