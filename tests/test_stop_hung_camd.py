"""Round 18 #211: a Stop gives its token back BEFORE the calibration jobs' cancel (the camd POST) and runs that cancel on a thread of its own.
A camd that hangs for seconds therefore refuses nothing: a driving command admitted after the Stop's run has applied the stop is not refused
(default tier), and the admitted-under-100 ms bound on that admission is the timing test's claim (nightly tier)."""

from __future__ import annotations

import threading
import time

import pytest

from host.served.stopadmission import StopAdmission

DRIVE = frozenset({"drive"})


class _Trim:
    def close_follow(self):
        pass

    def freeze_trim(self):
        pass

    def frozen(self):
        return False


def _admission(cancel):
    applied = threading.Event()
    stops: dict = {}

    def run(msg):
        stops["applied_at"] = time.monotonic()
        applied.set()
        return None

    adm = StopAdmission(_Trim(), run, lambda *a: None, lambda fn: fn(), cancel=cancel)
    return adm, applied, stops


def _drive_after_stop_behind_hung_camd():
    cancel_started = threading.Event()

    def hung_cancel():  # a camd POST that does not answer for 3 s
        cancel_started.set()
        time.sleep(3.0)

    adm, applied, stops = _admission(hung_cancel)
    adm.admit("stop-1", "stop", True, {"type": "stop"}, DRIVE)
    adm.run_stop({"type": "stop"})  # the G474 stop applied; the token goes back; cancel runs on its own thread
    assert applied.is_set()
    t0 = time.monotonic()
    refused = adm.admit("drive-1", "drive", False, {"type": "drive"}, DRIVE)
    return refused, time.monotonic() - t0, cancel_started


def test_a_hung_camd_does_not_refuse_the_drive_after_a_stop():
    refused, _dt, cancel_started = _drive_after_stop_behind_hung_camd()
    assert refused is None, "the drive was refused after the Stop applied"
    assert cancel_started.wait(5), "the cancel never started"  # it does run, on its thread (hang guard only)


@pytest.mark.timing
def test_a_hung_camd_does_not_delay_the_drive_after_a_stop():
    refused, dt, cancel_started = _drive_after_stop_behind_hung_camd()
    assert refused is None, "the drive was refused after the Stop applied"
    assert dt < 0.1, f"the drive took {dt * 1000:.0f} ms behind a hung camd"
    assert cancel_started.wait(5), "the cancel never started"  # it does run, on its thread (hang guard only)


def test_the_token_is_given_back_before_the_cancel_is_called():
    order: list[str] = []
    adm, _applied, _stops = _admission(lambda: order.append(f"cancel (pending={adm.pending()})"))
    adm.admit("stop-1", "stop", True, {"type": "stop"}, DRIVE)
    adm.run_stop({"type": "stop"})
    for _ in range(100):
        if order:
            break
        time.sleep(0.01)
    assert order == ["cancel (pending=False)"], f"the cancel ran while the token was still held: {order}"
