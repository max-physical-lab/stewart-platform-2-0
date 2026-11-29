"""X62 hotfix, legsd side. (1) A real CDC write that stalls 5-8 ms (the W-C losses: the G474 accepted the bytes 5-8 ms late) is not a dead
link: the real port's budget rides it out. (2) The run statistics are computed in a worker process, not a thread of the daemon, and the
worker's answer is the in-process fit (host/legs/statpool.py, statworker.py)."""

from __future__ import annotations

import inspect
import threading
import time

import numpy as np
import pytest

from host import linkio, machsel
from host.legs import runstat
from host.legs.statpool import StatPool


class StallPort:
    """A pyserial port: a write that the OS takes `stall` seconds late, and pyserial's own timeout (raises past `write_timeout`)."""

    def __init__(self, stall: float, write_timeout: float):
        self.stall, self.write_timeout = stall, write_timeout

    def write(self, data: bytes) -> int:
        time.sleep(self.stall)
        if self.stall > self.write_timeout:
            raise TimeoutError("write timeout")
        return len(data)


def _transport(stall: float, budget: float) -> linkio.SerialTransport:
    tp: linkio.SerialTransport = linkio.SerialTransport.__new__(linkio.SerialTransport)
    tp._serial = type("S", (), {"SerialException": OSError})  # pyright: ignore[reportAttributeAccessIssue] — test stub for the pyserial module
    tp.port, tp.device, tp._wrote = StallPort(stall, budget), "/dev/stub", time.monotonic()  # pyright: ignore[reportAttributeAccessIssue] — a stalling stub stands in for serial.Serial
    return tp


@pytest.mark.parametrize("stall", [0.005, 0.0058, 0.0075, 0.008])
def test_a_5_to_8_ms_stalled_write_on_the_real_port_is_not_a_dead_link(stall):
    tp = _transport(stall, linkio.REAL_WRITE_TIMEOUT)
    tp.write(b"\x00" * 37)  # a TARGET: it goes, late; no LinkClosed


def test_the_real_port_budget_is_80_ms_and_the_machine_selection_uses_it():
    assert linkio.REAL_WRITE_TIMEOUT == pytest.approx(0.08)
    assert "REAL_WRITE_TIMEOUT if spec.kind == \"real\"" in inspect.getsource(machsel)
    with pytest.raises(linkio.LinkClosed):
        _transport(0.10, linkio.REAL_WRITE_TIMEOUT).write(b"\x00")  # a stall past the budget is still a dead link


def _buf(n: int = 400, delay: int = 10) -> list:
    """A run buffer: (t, cmd, read) per tick at 800 Hz; read is cmd `delay` ticks later (so the fit has a delay to find)."""
    t = np.arange(n) / 800.0
    cmd = np.stack([np.degrees(0.3 * np.sin(2 * np.pi * 1.0 * t + k)) for k in range(6)], axis=1)
    read = np.vstack([np.repeat(cmd[:1], delay, axis=0), cmd[:-delay]])
    return [(float(t[i]), cmd[i].tolist(), read[i].tolist()) for i in range(n)]


def test_the_run_stat_is_the_in_process_fit_computed_in_a_worker():
    buf = _buf()
    want = runstat.stat([b[0] for b in buf], [b[1] for b in buf], [b[2] for b in buf])
    pool = StatPool(log=lambda *a: None)
    got: dict = {}
    done = threading.Event()

    def cb(res: dict) -> None:
        got.update(res)
        done.set()

    t0 = time.monotonic()
    pool.submit(buf, cb)
    assert done.wait(60), "the worker never answered"
    assert "error" not in got
    assert got["delay_ms"] == pytest.approx(want["delay_ms"], abs=1e-6)
    assert got["slow"] == want["slow"]
    assert time.monotonic() - t0 < 60
