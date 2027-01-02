"""The shared fixtures of the trim-freeze tests (tests/test_stop_trim_freeze.py, tests/test_stop_trim_freeze_writes.py): a host and the run
helper. Split out so each test module stays under the file limit."""

from __future__ import annotations


import numpy as np

from host.session.host import Host


def run(host, n, mode) -> list:
    """Ticks `host` in `mode` for n ticks, returning the sent angles (the same helper as test_host_trim, local so this file stands alone)."""
    from tests.test_host_trim import run as _run

    return _run(host, n, mode)


def drive_host(rig_json, cal0: float):
    """A host with a calibrated zero error to ramp toward, and its trim at zero (taken, not yet moved)."""
    from hwc.serve.machine.modes import Follow

    h = Host(rig_json)
    h.cal = np.array([cal0, 0, 0, 0, 0, 0], float)
    h.trim = np.zeros(6)
    return h, Follow(lambda t: np.zeros(6))
