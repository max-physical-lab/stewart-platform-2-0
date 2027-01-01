"""The keeper (host/client/keeper.py) lets the hold go however often it is told to stop: a TERM to its task's whole tree arrives twice (`uv run`
passes its own on), and a second one inside the release left the hold to run out, which the hub counts as a fault (#1171)."""

from host.session.holding import HOLDS as holding
import os
import signal
import threading
import time

import pytest

from host.client import keeper
from hwc.client import keeper as hwc_keeper


def test_a_second_term_during_the_release_does_not_cut_it_short(monkeypatch):
    released = []

    def release(self):  # the second TERM lands while the release is under way, as `uv run`'s copy of the first did
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.05)
        released.append(True)

    monkeypatch.setattr(keeper.Keeper, "take", lambda self, wait_s: None)
    monkeypatch.setattr(keeper.Keeper, "renew", lambda self: True)
    monkeypatch.setattr(keeper.Keeper, "release", release)
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.02)
    monkeypatch.setenv(holding.env, "outer")  # (main sets it: put back after)
    before = signal.getsignal(signal.SIGTERM)
    threading.Timer(0.2, os.kill, (os.getpid(), signal.SIGTERM)).start()  # the first: the task is cancelled
    try:
        with pytest.raises(SystemExit) as stopped:
            keeper.main(["--id", "w1", "--for", "1", "--hub", "http://127.0.0.1:9"])
    finally:
        signal.signal(signal.SIGTERM, before)
    assert stopped.value.code == 128 + signal.SIGTERM
    assert released == [True]
