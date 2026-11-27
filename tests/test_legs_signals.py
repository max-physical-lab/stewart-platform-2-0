"""SIGTERM and SIGHUP stop the legs daemon the way an exception does: the engine stops the machine (`STOP: terminated by <SIG>` in its log),
the session closes, the process exits 0 within 5 s, and the ctl status file is removed. A real emulated daemon as a subprocess."""

import os
import signal
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _start(tmp_path, env_extra=None):
    runs, ctl = tmp_path / "runs", tmp_path / "ctl"
    out = open(tmp_path / "stdout.txt", "w")
    env = {**os.environ, "SP2_CALIBRATION": str(tmp_path / "calibration.json"), **(env_extra or {})}
    proc = subprocess.Popen(
        [sys.executable, "-m", "host.legs.daemon", "--machine", "emu", "--scale", "0.25", "--port", "0",
         "--ctl", str(ctl), "--runs", str(runs)],
        cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
    return proc, ctl, out


def _wait(pred, what, wall=120.0):
    t0 = time.time()
    while time.time() - t0 < wall:
        if pred():
            return
        time.sleep(0.2)
    raise AssertionError(f"timeout waiting for {what}")


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_signal_stops_the_machine_and_exits_zero(tmp_path, sig):
    proc, ctl, out = _start(tmp_path)
    try:
        status = ctl / "status.txt"
        _wait(lambda: status.exists() and "state=" in status.read_text(), "the first status file")
        proc.send_signal(sig)
        rc = proc.wait(timeout=5)  # must exit within 5 s
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        out.close()
    log = (tmp_path / "stdout.txt").read_text()
    assert rc == 0, log
    assert f"STOP: terminated by {sig.name}" in log  # the engine's shutdown path ran: do_stop -> machine power stop
    assert not status.exists()  # the daemon's finally removed its status file
